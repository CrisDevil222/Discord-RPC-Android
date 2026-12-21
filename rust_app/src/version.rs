use once_cell::sync::Lazy;
use regex::Regex;

pub const APP_NAME: &str = "Discord RPC Android";
pub const APP_ID: &str = "DiscordRPCAndroid";
pub const APP_VERSION: &str = "3.0.0";
pub const APP_PUBLISHER: &str = "CrisDevil222";
pub const GITHUB_REPO: &str = "CrisDevil222/Discord-RPC-Android";
pub const EXE_ASSET_NAME: &str = "Discord-RPC-Android.exe";

static SEMVER_RE: Lazy<Regex> =
    Lazy::new(|| Regex::new(r"(\d+)(?:\.(\d+))?(?:\.(\d+))?").unwrap());

pub fn parse_version(version_str: &str) -> (u32, u32, u32) {
    if let Some(caps) = SEMVER_RE.captures(version_str) {
        let major = caps.get(1).and_then(|m| m.as_str().parse().ok()).unwrap_or(0);
        let minor = caps.get(2).and_then(|m| m.as_str().parse().ok()).unwrap_or(0);
        let patch = caps.get(3).and_then(|m| m.as_str().parse().ok()).unwrap_or(0);
        (major, minor, patch)
    } else {
        (0, 0, 0)
    }
}

pub fn is_newer_version(latest_tag: &str, current_version: &str) -> bool {
    parse_version(latest_tag) > parse_version(current_version)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_semver_comparison() {
        assert_eq!(parse_version("v3.0.0"), (3, 0, 0));
        assert!(is_newer_version("v3.1.0", "3.0.0"));
        assert!(is_newer_version("v3.0.1", "3.0.0"));
        assert!(!is_newer_version("v3.0.0", "3.0.0"));
        assert!(!is_newer_version("v2.3.4", "3.0.0"));
    }
}
