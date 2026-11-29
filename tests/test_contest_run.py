from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from agent import contest_run
from agent.launch import write_json
from evaluation.external import load_manifest


class ContestRunTests(unittest.TestCase):
    def test_task_folder_creates_run_manifest_even_with_saved_manifest_configured(self):
        with TemporaryDirectory() as tmp:
            source=Path(tmp)
            tasks=source/"unpacked tasks"/"1"
            tasks.mkdir(parents=True)
            (tasks/"statement.md").write_text(
                "Лимиты соревнования: 0.5 секунды CPU, 128 МиБ памяти.\n\nPrint an integer.",encoding="utf-8")
            (tasks/"1-correct.py").write_text("print(1)\n")
            (tasks/"1-1.py").write_text("print(2)\n")

            def output_in_tmp(path,data):
                write_json(source/path,data)

            with patch.dict("os.environ",{"AVITOHACK_CONTEST_CWD":tmp,"AVITOHACK_MANIFEST":"unused.json"}), patch(
                    "agent.launch.write_json",side_effect=output_in_tmp), patch("agent.contest_run.os.execvp") as launch:
                contest_run.main(["1000000","1000000","40","unpacked tasks"])

            argv=launch.call_args.args[1]
            manifest=Path(argv[argv.index("--manifest")+1])
            self.assertEqual(manifest.parent,Path(argv[argv.index("--run")+1]))
            self.assertEqual(manifest.name,"contest-manifest.json")
            loaded=load_manifest(source/manifest,True)
            self.assertEqual(loaded["1"].judge["time_limit_s"],0.5)
            self.assertEqual(loaded["1"].judge["memory_limit_mb"],128)
            self.assertEqual(loaded["1"].supplied["oracle"]["code"],"print(1)\n")

    def test_three_argument_form_can_still_use_a_saved_manifest(self):
        with TemporaryDirectory() as tmp:
            manifest=Path(tmp)/"manifest.json"
            manifest.touch()
            with patch.dict("os.environ",{"AVITOHACK_MANIFEST":str(manifest)}), patch(
                    "agent.contest_run.os.execvp") as launch:
                contest_run.main(["100","200","1"])
            argv=launch.call_args.args[1]
            self.assertEqual(argv[argv.index("--manifest")+1],str(manifest))
