"""Small offline installer fixtures; no model download or execution."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from retrieval import install_bundle as ib


def sha(b):
    return hashlib.sha256(b).hexdigest()


class InstallBundleTests(unittest.TestCase):
    def fixture(self, path):
        bundle=path/"bundle"
        bundle.mkdir()
        entries=[]
        manifest={}
        for i,(name,key) in enumerate(ib.OUTPUTS.items()):
            raw=(name+" fixture").encode()
            part=gzip.compress(raw,mtime=0)
            filename=f"{i}.gz"
            (bundle/filename).write_bytes(part)
            entry=dict(path=name,sha256=sha(raw),size=len(raw),
                       parts=[dict(file=filename,encoding="gzip",sha256=sha(part),size=len(part))])
            entries.append(entry)
            if key:
                manifest[key]=sha(raw)
        (bundle/"manifest.json").write_text(json.dumps(manifest))
        (bundle/"bundle.json").write_text(json.dumps(dict(format=1,files=entries)))
        return bundle,entries

    def fake_verify(self,root,manifest,entries):
        for e in entries:
            p=root/e["path"]
            if not p.is_file() or ib.digest(p)!=e["sha256"]:
                raise ValueError("different cache")
        return {"mode":"embedding"}

    def test_backup_idempotence_and_no_silent_replacement(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            bundle,entries=self.fixture(base)
            root=base/"cache"
            root.mkdir()
            (root/"marker").write_text("old")
            with patch.object(ib,"verify",side_effect=self.fake_verify):
                with self.assertRaisesRegex(ValueError,"Existing cache differs"):
                    ib.install(root,bundle=bundle)
                self.assertEqual((root/"marker").read_text(),"old")
                r=ib.install(root,bundle=bundle,replace_existing=True)
                self.assertEqual((Path(r["backup"])/"marker").read_text(),"old")
                self.assertFalse((root/"marker").exists())
                self.assertTrue(ib.install(root,bundle=bundle)["already_installed"])
            self.assertFalse(root.with_name(root.name+".install-lock").exists())

    def test_existing_empty_cache_is_valid_install_target(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d);bundle,_=self.fixture(base)
            root=base/"cache";root.mkdir()
            with patch.object(ib,"verify",side_effect=self.fake_verify):
                result=ib.install(root,bundle=bundle)
                self.assertIsNone(result["backup"])
                self.assertFalse(result["already_installed"])
                self.assertTrue(ib.install(root,bundle=bundle)["already_installed"])

    def test_corrupt_part_refuses_before_mutating_old_cache(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            bundle,_=self.fixture(base)
            root=base/"cache"
            root.mkdir()
            (root/"marker").write_text("old")
            f=bundle/"0.gz"
            b=f.read_bytes()
            f.write_bytes(bytes([b[0]^1])+b[1:])
            with self.assertRaisesRegex(ValueError,"checksum"):
                ib.install(root,bundle=bundle,replace_existing=True)
            self.assertEqual((root/"marker").read_text(),"old")

    def test_staged_failure_preserves_existing_cache(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            bundle,_=self.fixture(base)
            root=base/"cache"
            root.mkdir()
            (root/"marker").write_text("old")
            with patch.object(ib,"verify",side_effect=[ValueError("old"),RuntimeError("model failed")]):
                with self.assertRaisesRegex(RuntimeError,"model failed"):
                    ib.install(root,bundle=bundle,replace_existing=True)
            self.assertEqual((root/"marker").read_text(),"old")
            self.assertFalse(root.with_name(root.name+".install-lock").exists())
            self.assertFalse(list(base.glob("cache.backup-*")))

    def test_fresh_install_and_bounded_unpack(self):
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            bundle,entries=self.fixture(base)
            root=base/"cache"
            with patch.object(ib,"verify",side_effect=self.fake_verify):
                self.assertIsNone(ib.install(root,bundle=bundle)["backup"])
            self.assertTrue(root.is_dir())
            manifest,items=ib.read_bundle(bundle)
            items[0]["size"]=1
            with self.assertRaisesRegex(ValueError,"expanded beyond"):
                ib.unpack(bundle,base/"unpack",items)
