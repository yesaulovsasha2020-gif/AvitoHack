"""Download and build the local retrieval index."""
import argparse
import hashlib
import urllib.request
import time
from . import rag

REVISION = "761b726dd34fb83930e26aab4e9ac3899aa1fa78"
MODEL_URL = "https://huggingface.co/Xenova/multilingual-e5-small/resolve/" + REVISION
FILES = [
    ("data/Codehacks.zip", "https://api.figshare.com/v2/file/download/53210096?download=1", "md5", "148b345943f2be6290a0e6d1fc7030ef"),
    ("model/tokenizer.json", MODEL_URL + "/tokenizer.json?download=true", "sha256", "0b44a9d7b51c3c62626640cda0e2c2f70fdacdc25bbbd68038369d14ebdf4c39"),
    ("model/model.onnx", MODEL_URL + "/onnx/model_quantized.onnx?download=true", "sha256", "f80102d3f2a1229f387d3c81909990d8945513e347b0eab049f7de3c6f98c193"),
]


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
    # Figshare redirects can expire in intermediary caches.
    if "api.figshare.com" in url:
        url += "&nocache=" + str(int(time.time()))
    if tmp.exists() and digest(tmp, algorithm) == expected:
        tmp.replace(path)
        return
    offset = tmp.stat().st_size if tmp.exists() else 0
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        append = offset and response.status == 206 and response.headers.get("Content-Range","").startswith(f"bytes {offset}-")
        with tmp.open("ab" if append else "wb") as out:
            for chunk in iter(lambda: response.read(1024 * 1024), b""):
                out.write(chunk)
    if digest(tmp, algorithm) != expected:
        raise RuntimeError(f"Checksum mismatch: {tmp}")
    tmp.replace(path)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download-only", action="store_true")
    parser.add_argument("--skip-codeflaws", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--lexical-only", action="store_true", help="Skip embedding model and vector build")
    parser.add_argument("--precomputed", action="store_true", help="Install the published complete RAG bundle (default)")
    parser.add_argument("--build-from-source", action="store_true", help="Download original source data and rebuild instead")
    parser.add_argument("--replace-existing", action="store_true", help="Preserve incompatible cache as a backup and install bundle")
    args = parser.parse_args()
    legacy = args.download_only or args.lexical_only or args.build_from_source
    if args.precomputed and legacy:
        parser.error("--precomputed cannot be combined with source/download/lexical options")
    if args.replace_existing and legacy:
        parser.error("--replace-existing is only for the precomputed bundle")
    if not legacy:
        from .install_bundle import install
        import json
        print(json.dumps(install(rag.ROOT, replace_existing=args.replace_existing), indent=2))
        return
    files = FILES[:1] if args.lexical_only else FILES
    for name, url, algorithm, expected in files:
        download(rag.ROOT / name, url, algorithm, expected)
    if not args.download_only:
        if not rag.DB.exists():
            rag.build()
        if not args.lexical_only:
            rag.build_vectors()
        print("Retrieval ready:", rag.ROOT)

if __name__ == "__main__":
    main()
