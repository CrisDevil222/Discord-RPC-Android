use serde_json::{json, Value};
use std::fs::{self, File, OpenOptions};
use std::io::{Read, Write};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

pub fn format_rpc_lines(
    name: &str,
    details: &str,
    state: &str,
    has_party: bool,
) -> (String, Option<String>, Option<String>, bool) {
    let explicit_name = name.trim();
    let clean_details = details.trim();
    let clean_state = state.trim();

    if !explicit_name.is_empty() && explicit_name != clean_details {
        return (
            truncate_128(explicit_name),
            (!clean_details.is_empty()).then(|| truncate_128(clean_details)),
            (!clean_state.is_empty()).then(|| truncate_128(clean_state)),
            false,
        );
    }

    let activity_name = if !explicit_name.is_empty() {
        truncate_128(explicit_name)
    } else if !clean_details.is_empty() {
        truncate_128(clean_details)
    } else {
        "Android Game".to_string()
    };

    if clean_state.is_empty() {
        return (activity_name, None, None, true);
    }

    if let Some((head, tail)) = clean_state.split_once(" • ") {
        let h = head.trim();
        let t = tail.trim();
        if h.chars().count() >= 2 && t.chars().count() >= 2 {
            return (
                activity_name,
                Some(truncate_128(h)),
                Some(truncate_128(t)),
                true,
            );
        }
    }

    if has_party {
        return (activity_name, None, Some(truncate_128(clean_state)), true);
    }

    (activity_name, Some(truncate_128(clean_state)), None, true)
}

fn truncate_128(s: &str) -> String {
    s.chars().take(128).collect()
}

fn resolve_status_display_code(
    key: &str,
    promoted_name: bool,
    has_details: bool,
    has_state: bool,
) -> u8 {
    let k = key.trim().to_lowercase();
    if promoted_name && k == "details" {
        return 0; // StatusDisplayType::NAME
    }
    match k.as_str() {
        "name" => 0,
        "state" => {
            if !has_state && has_details {
                2
            } else {
                1
            }
        }
        "details" => 2,
        _ => if promoted_name { 0 } else { 2 },
    }
}

pub fn discover_discord_pipes() -> Vec<String> {
    let mut found: Vec<(u32, String)> = Vec::new();
    if let Ok(entries) = fs::read_dir(r"\\.\pipe") {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if let Some(num_str) = name.strip_prefix("discord-ipc-") {
                let idx = num_str.parse::<u32>().unwrap_or(99);
                found.push((idx, format!(r"\\.\pipe\{}", name)));
            }
        }
    }
    if !found.is_empty() {
        found.sort_by_key(|(idx, _)| *idx);
        found.dedup_by(|a, b| a.1 == b.1);
        return found.into_iter().map(|(_, p)| p).collect();
    }
    (0..10).map(|i| format!(r"\\.\pipe\discord-ipc-{}", i)).collect()
}

pub struct PresenceUpdateArgs<'a> {
    pub client_id_override: &'a str,
    pub name: &'a str,
    pub details: &'a str,
    pub state: &'a str,
    pub large_image: &'a str,
    pub large_text: &'a str,
    pub small_image: &'a str,
    pub small_text: &'a str,
    pub large_url: &'a str,
    pub start_time_sec: Option<u64>,
    pub party_id: &'a str,
    pub party_size: Option<[u32; 2]>,
}

pub struct PresenceManager {
    default_client_id: String,
    active_client_id: String,
    status_display_type_key: String,
    fallback_image: String,
    min_minor_interval: Duration,
    pipe: Option<File>,
    connected: bool,
    last_major_sig: String,
    last_full_sig: String,
    last_update_ts: Instant,
    is_cleared: bool,
}

impl PresenceManager {
    pub fn new(client_id: &str, status_display_type: &str, fallback_image: &str) -> Self {
        let cid = client_id.trim().to_string();
        Self {
            active_client_id: cid.clone(),
            default_client_id: cid,
            status_display_type_key: status_display_type.to_string(),
            fallback_image: fallback_image.to_string(),
            min_minor_interval: Duration::from_secs(15),
            pipe: None,
            connected: false,
            last_major_sig: String::new(),
            last_full_sig: String::new(),
            last_update_ts: Instant::now() - Duration::from_secs(60),
            is_cleared: true,
        }
    }

    pub fn is_connected(&self) -> bool {
        self.connected && self.pipe.is_some()
    }

    pub fn connect(&mut self) -> bool {
        let cid = self.active_client_id.clone();
        self.connect_with_id(&cid)
    }

    fn connect_with_id(&mut self, client_id: &str) -> bool {
        self.close();
        self.active_client_id = client_id.trim().to_string();

        for pipe_path in discover_discord_pipes() {
            if let Ok(mut file) = OpenOptions::new().read(true).write(true).open(&pipe_path) {
                let hs = json!({
                    "v": 1,
                    "client_id": self.active_client_id,
                });
                if Self::write_frame(&mut file, 0, &hs).is_err() {
                    continue;
                }
                if let Ok((_, resp)) = Self::read_frame(&mut file) {
                    if resp.get("code").is_some() || resp.get("evt") == Some(&Value::String("ERROR".into())) {
                        continue;
                    }
                    self.pipe = Some(file);
                    self.connected = true;
                    return true;
                }
            }
        }
        self.connected = false;
        self.pipe = None;
        false
    }

    pub fn close(&mut self) {
        if let Some(mut file) = self.pipe.take() {
            let bye = json!({
                "v": 1,
                "client_id": self.active_client_id,
            });
            let _ = Self::write_frame(&mut file, 2, &bye);
            let _ = file.flush();
        }
        self.connected = false;
    }

    pub fn clear(&mut self) {
        if self.is_cleared {
            return;
        }
        if let Some(file) = self.pipe.as_mut() {
            let nonce = Self::nonce();
            let pkt = json!({
                "cmd": "SET_ACTIVITY",
                "args": {
                    "pid": std::process::id(),
                    "activity": Value::Null,
                },
                "nonce": nonce,
            });
            if Self::write_frame(file, 1, &pkt).is_ok() {
                let _ = Self::read_frame(file);
            } else {
                self.connected = false;
            }
        }
        self.last_major_sig.clear();
        self.last_full_sig.clear();
        self.is_cleared = true;
    }

    pub fn update(&mut self, args: PresenceUpdateArgs<'_>) -> bool {
        let desired_cid = if args.client_id_override.trim().is_empty() {
            self.default_client_id.clone()
        } else {
            args.client_id_override.trim().to_string()
        };

        if !self.is_connected() || desired_cid != self.active_client_id {
            if !self.connect_with_id(&desired_cid) {
                return false;
            }
        }

        let has_party = !args.party_id.is_empty() && args.party_size.is_some();
        let (act_name, rpc_details, rpc_state, promoted_name) =
            format_rpc_lines(args.name, args.details, args.state, has_party);

        let large_img = if args.large_image.trim().is_empty() {
            self.fallback_image.clone()
        } else {
            args.large_image.trim().to_string()
        };
        let large_txt = if args.large_text.trim().is_empty() {
            act_name.clone()
        } else {
            truncate_128(args.large_text.trim())
        };

        let display_code = resolve_status_display_code(
            &self.status_display_type_key,
            promoted_name,
            rpc_details.is_some(),
            rpc_state.is_some(),
        );

        let major_sig = format!(
            "{}|{}|{:?}|{:?}|{}|{:?}|{:?}|{}",
            desired_cid,
            act_name,
            rpc_details,
            rpc_state,
            large_img,
            args.start_time_sec,
            args.party_size,
            display_code
        );
        let full_sig = format!(
            "{}|{}|{}|{}|{}",
            major_sig, large_txt, args.small_image, args.small_text, args.large_url
        );

        let now = Instant::now();
        if !self.is_cleared && self.last_full_sig == full_sig {
            return true;
        }
        if !self.is_cleared
            && !self.last_major_sig.is_empty()
            && self.last_major_sig == major_sig
            && now.duration_since(self.last_update_ts) < self.min_minor_interval
        {
            return true;
        }

        let mut assets = serde_json::Map::new();
        if !large_img.is_empty() {
            assets.insert("large_image".into(), Value::String(large_img));
        }
        if !large_txt.is_empty() {
            assets.insert("large_text".into(), Value::String(large_txt));
        }
        if !args.large_url.trim().is_empty() {
            assets.insert("large_url".into(), Value::String(args.large_url.trim().into()));
        }
        if !args.small_image.trim().is_empty() {
            assets.insert("small_image".into(), Value::String(args.small_image.trim().into()));
        }
        if !args.small_text.trim().is_empty() {
            assets.insert(
                "small_text".into(),
                Value::String(truncate_128(args.small_text.trim())),
            );
        }

        let mut act = serde_json::Map::new();
        act.insert("type".into(), json!(0));
        act.insert("status_display_type".into(), json!(display_code));
        act.insert("name".into(), Value::String(act_name));
        act.insert("instance".into(), json!(true));
        if let Some(d) = rpc_details {
            act.insert("details".into(), Value::String(d));
        }
        if let Some(s) = rpc_state {
            act.insert("state".into(), Value::String(s));
        }
        if let Some(st) = args.start_time_sec {
            act.insert("timestamps".into(), json!({ "start": st }));
        }
        if !assets.is_empty() {
            act.insert("assets".into(), Value::Object(assets));
        }
        if has_party {
            if let Some(sz) = args.party_size {
                act.insert(
                    "party".into(),
                    json!({
                        "id": args.party_id,
                        "size": [sz[0], sz[1]],
                    }),
                );
            }
        }

        let pkt = json!({
            "cmd": "SET_ACTIVITY",
            "args": {
                "pid": std::process::id(),
                "activity": Value::Object(act),
            },
            "nonce": Self::nonce(),
        });

        if self.send_and_ack(&pkt) {
            self.last_major_sig = major_sig;
            self.last_full_sig = full_sig;
            self.last_update_ts = now;
            self.is_cleared = false;
            return true;
        }

        if self.connect_with_id(&desired_cid) && self.send_and_ack(&pkt) {
            self.last_major_sig = major_sig;
            self.last_full_sig = full_sig;
            self.last_update_ts = now;
            self.is_cleared = false;
            return true;
        }

        self.connected = false;
        false
    }

    fn send_and_ack(&mut self, pkt: &Value) -> bool {
        let Some(file) = self.pipe.as_mut() else {
            return false;
        };
        if Self::write_frame(file, 1, pkt).is_err() {
            return false;
        }
        Self::read_frame(file).is_ok()
    }

    fn write_frame(file: &mut File, op: u32, payload: &Value) -> std::io::Result<()> {
        let raw = serde_json::to_vec(payload)?;
        let mut buf = Vec::with_capacity(8 + raw.len());
        buf.extend_from_slice(&op.to_le_bytes());
        buf.extend_from_slice(&(raw.len() as u32).to_le_bytes());
        buf.extend_from_slice(&raw);
        file.write_all(&buf)?;
        file.flush()
    }

    fn read_frame(file: &mut File) -> std::io::Result<(u32, Value)> {
        let mut hdr = [0u8; 8];
        file.read_exact(&mut hdr)?;
        let op = u32::from_le_bytes([hdr[0], hdr[1], hdr[2], hdr[3]]);
        let len = u32::from_le_bytes([hdr[4], hdr[5], hdr[6], hdr[7]]) as usize;
        if len > 4 * 1024 * 1024 {
            return Err(std::io::Error::new(
                std::io::ErrorKind::InvalidData,
                "IPC frame too large",
            ));
        }
        let mut body = vec![0u8; len];
        file.read_exact(&mut body)?;
        let val: Value = serde_json::from_slice(&body)
            .map_err(|e| std::io::Error::new(std::io::ErrorKind::InvalidData, e))?;
        Ok((op, val))
    }

    fn nonce() -> String {
        let ns = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        format!("{}", ns)
    }
}

impl Drop for PresenceManager {
    fn drop(&mut self) {
        self.close();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_format_rpc_lines_pubg_and_generic() {
        let (name, det, st, promoted) = format_rpc_lines(
            "",
            "PUBG Mobile VN",
            "In Lobby • Classic - Rondo - Ranked • Squad • TPP",
            false,
        );
        assert_eq!(name, "PUBG Mobile VN");
        assert_eq!(det.as_deref(), Some("In Lobby"));
        assert_eq!(
            st.as_deref(),
            Some("Classic - Rondo - Ranked • Squad • TPP")
        );
        assert!(promoted);

        let (g_name, g_det, g_st, _) =
            format_rpc_lines("", "Garena Liên Quân Mobile", "Playing", false);
        assert_eq!(g_name, "Garena Liên Quân Mobile");
        assert_eq!(g_det.as_deref(), Some("Playing"));
        assert!(g_st.is_none());
    }
}
