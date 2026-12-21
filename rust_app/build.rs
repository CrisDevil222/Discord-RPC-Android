use flate2::write::GzEncoder;
use flate2::Compression;
use std::env;
use std::fs::{self, File};
use std::io::Write;
use std::path::PathBuf;

fn compress_asset(src: &PathBuf, dst: &PathBuf) {
    println!("cargo:rerun-if-changed={}", src.display());
    let data = fs::read(src).unwrap_or_else(|e| panic!("Missing embedded asset {}: {}", src.display(), e));
    let out_file = File::create(dst).expect("Failed to create compressed output");
    let mut encoder = GzEncoder::new(out_file, Compression::best());
    encoder.write_all(&data).expect("Failed to compress embedded asset");
    encoder.finish().expect("Failed to finalize gzip stream");
}

fn main() {
    let manifest_dir = PathBuf::from(env::var("CARGO_MANIFEST_DIR").unwrap());
    let emb_dir = manifest_dir.join("embedded");
    let out_dir = PathBuf::from(env::var("OUT_DIR").unwrap());

    compress_asset(
        &emb_dir.join("PP-OCRv6_det_tiny.onnx"),
        &out_dir.join("det_model.onnx.gz"),
    );
    compress_asset(
        &emb_dir.join("latin_PP-OCRv5_rec_mobile.onnx"),
        &out_dir.join("rec_model.onnx.gz"),
    );
    compress_asset(
        &emb_dir.join("onnxruntime.dll"),
        &out_dir.join("onnxruntime.dll.gz"),
    );

    println!("cargo:rerun-if-changed={}", emb_dir.join("latin_dict.txt").display());
    println!("cargo:rerun-if-changed={}", emb_dir.join("app_icon.ico").display());

    if env::var("CARGO_CFG_TARGET_OS").unwrap_or_default() == "windows" {
        let ico_path = emb_dir.join("app_icon.ico");
        if ico_path.is_file() {
            let mut res = winresource::WindowsResource::new();
            res.set_icon(ico_path.to_str().unwrap());
            let _ = res.compile();
        }
    }
}
