import re
import unittest
from pathlib import Path
from evaluation.validators import validate

ROOT = Path(__file__).resolve().parents[1] / "data/problems"

class ValidationTests(unittest.TestCase):
    def test_examples(self):
        for i in range(1,11):
            text=(ROOT/str(i)/"statement.md").read_text()
            examples=re.findall(r"\*\*Ввод\*\*\s*\\? *\x60\x60\x60\n(.*?)\x60\x60\x60",text,re.S)
            self.assertTrue(examples,i)
            for x in examples:
                with self.subTest(problem=i,input=x):
                    self.assertTrue(validate(i,x))

    def test_invalid_inputs(self):
        invalid={1:"0 2 3 4 5\n",2:"1\n0\n",3:"2\na\na\n1\n2\n",
                 4:"2 10\n1\n2 3\n",5:"1\n24 0 0 0\n",6:"1\n"+"1 "*30,
                 7:"4\n6 6 0 0\n",8:"3 1\n1 2\n1 3\n",
                 9:"1\n"+"9"*5001+"\n",10:"4 1 1\n0 0\n3 3\n0 3\n3 0\n"}
        for i,x in invalid.items():
            with self.subTest(problem=i):
                self.assertFalse(validate(i,x))

    def test_special_valid_cases(self):
        good={1:"1 1 1 1 2\n",2:"1000000000\n1\n",
              3:"1\nabc\n2\n1 1\n",4:"1 1\n100\n1\n",
              5:"1\n23 59 0 0\n",6:"1\n"+" ".join(["1"]*31)+"\n",
              7:"1\n0\n",8:"2 2\n1 2\n1 2\n1 2\n",
              9:"3\n-1\n0\n"+"9"*5000+"\n",
              10:"1 0 0\n1 1\n"}
        for i,x in good.items():
            with self.subTest(problem=i):
                self.assertTrue(validate(i,x))
