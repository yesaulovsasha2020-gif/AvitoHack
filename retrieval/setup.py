"""Download and build the local retrieval index."""
import argparse
import hashlib
import urllib.request
from . import rag, codeflaws

REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
MODEL_URL = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/" + REVISION
FILES = [
    ("data/Codehacks.zip", "https://api.figshare.com/v2/file/download/53210096?download=1", "md5", "148b345943f2be6290a0e6d1fc7030ef"),
    ("model/tokenizer.json", MODEL_URL + "/tokenizer.json?download=true", "sha256", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    ("model/model.onnx", MODEL_URL + "/onnx/model_quantized.onnx?download=true", "sha256", "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
]

CODEFLAWS = ("data/codeflaws.tar.gz", "https://www.comp.nus.edu.sg/~release/codeflaws/codeflaws.tar.gz", "sha256", "2673fc16fa05590c5c1171f5b633594713ae9207346a3d0ba4c4d8b2eea82b11")

def digest(path, algorithm):
    h = hashlib.new(algorithm)
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def download(path, url, algorithm, expected):
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if digest(path, algorithm) != expected:
            raise RuntimeError(f"Existing file checksum mismatch: {path}")
        print("Verified", path, flush=True)
        return
    tmp = path.with_suffix(path.suffix + ".part")
    print("Downloading", path, flush=True)
    with urllib.request.urlopen(url, timeout=60) as response, tmp.open("wb") as out:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            out.write(chunk)
    if digest(tmp, algorithm) != expected:
        raise RuntimeError(f"Checksum mismatch: {tmp}")
    tmp.replace(path)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--skip-codeflaws", action="store_true", help="Build only Codehacks")
    args = parser.parse_args()
    for name, url, algorithm, expected in FILES + ([] if args.skip_codeflaws else [CODEFLAWS]):
        download(rag.ROOT / name, url, algorithm, expected)
    if not args.download_only:
        if not rag.DB.exists():
            rag.build()
        rag.build_vectors()
        if not args.skip_codeflaws:
            codeflaws.build()
        print("Retrieval ready:", rag.ROOT)

if __name__ == "__main__":
    main()
