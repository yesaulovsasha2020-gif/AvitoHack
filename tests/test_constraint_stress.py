"""Generation-only regression tests; expected properties are checked independently."""
import itertools
import unittest
from unittest.mock import patch

from agent.constraint_stress import GenerationError, generate, generate_report
from agent.generator import generate_from_contract


def integer(name,lo,hi,count=1):
    return {"name":name,"kind":"int","min":lo,"max":hi,"count":count}


def word(name,**kwargs):
    return {"name":name,"kind":"word",**kwargs}


def block(*fields,repeat=1):
    return {"fields":list(fields),"repeat":repeat}


def contract(blocks,rules=()):
    return {"blocks":blocks,"rules":list(rules),"unsupported":[],"status":"provisional"}


class ConstraintStressTests(unittest.TestCase):
    def test_seeded_arrays_and_no_execution(self):
        spec=contract([block(integer("n",1,100)),block(integer("a",-100,100,"n"))])
        with patch("sandbox.run",side_effect=AssertionError("generator ran sandbox")), \
             patch("evaluation.external.validator_result",side_effect=AssertionError("generator ran validator")):
            result=generate_report(spec,8,12,mode="structured",size=9)
            self.assertEqual(result,generate_report(spec,8,12,mode="structured",size=9))
        self.assertEqual(len(result["cases"]),12)
        self.assertEqual(result["validation"],"not_run")
        self.assertEqual(len(set(result["cases"])),12)
        for text in result["cases"]:
            n,values=text.splitlines()
            self.assertEqual(int(n),9)
            a=list(map(int,values.split()))
            self.assertEqual(len(a),9)
            self.assertTrue(all(-100<=x<=100 for x in a))
        self.assertNotEqual(result["cases"],generate(spec,9,12,mode="structured",size=9))

    def test_dependent_bounds_and_zero_row(self):
        spec=contract([block(integer("n",0,6)),block(integer("a",0,"2*n",count="n"))])
        result=generate(spec,0,6,mode="boundary")
        self.assertIn("0\n\n",result)
        for text in result:
            n,row=text.splitlines()
            a=list(map(int,row.split()))
            self.assertEqual(len(a),int(n))
            self.assertTrue(all(0<=x<=2*int(n) for x in a))

    def test_unique_and_ordering(self):
        spec=contract([block(integer("n",1,20)),block(integer("a",-10,30,"n"))],
                      [{"op":"unique","field":"a"},{"op":"nonincreasing","field":"a"}])
        for text in generate(spec,2,10,size=15):
            n,row=text.splitlines()
            a=list(map(int,row.split()))
            self.assertEqual(len(a),15)
            self.assertEqual(a,sorted(set(a),reverse=True))

    def test_bounded_sum_and_distinct(self):
        spec=contract([block(integer("n",2,12),integer("total",0,60)),
                       block(integer("a",-5,10,"n"))],
                      [{"op":"sum_eq","field":"a","value":"total"}])
        result=generate(spec,3,10,size=6,mode="structured")
        self.assertEqual(len(result),10)
        for text in result:
            header,row=text.splitlines()
            n,total=map(int,header.split())
            a=list(map(int,row.split()))
            self.assertEqual(len(a),n)
            self.assertEqual(sum(a),total)
            self.assertTrue(all(-5<=x<=10 for x in a))
        spec=contract([block(integer("n",1,20),integer("s",1,2),integer("t",1,2)),
                       block(integer("u",1,2),integer("v",1,2),repeat="n")],
                      [{"op":"different","a":"s","b":"t"},{"op":"different","a":"u","b":"v"}])
        for text in generate(spec,7,10,size=8,mode="structured"):
            head,*rows=text.splitlines()
            n,s,t=map(int,head.split())
            self.assertNotEqual(s,t)
            self.assertEqual(len(rows),n)
            for row in rows:
                a,b=map(int,row.split())
                self.assertNotEqual(a,b)

    def test_tournament_constructed_from_matches(self):
        # Independent small oracle enumerates actual outcomes, not the
        # validator's score-sequence criterion.
        n=4
        pairs=list(itertools.combinations(range(n),2))
        feasible=set()
        for outcomes in itertools.product(range(3),repeat=len(pairs)):
            scores=[0]*n
            for (a,b),outcome in zip(pairs,outcomes):
                scores[a]+=outcome
                scores[b]+=2-outcome
            feasible.add(tuple(sorted(scores,reverse=True)))
        spec=contract([block(integer("n",1,20)),block(integer("scores",0,"2*(n-1)","n"))],
                      [{"op":"tournament2","field":"scores"},{"op":"nonincreasing","field":"scores"}])
        result=generate_report(spec,11,8,size=n,mode="structured")
        self.assertGreaterEqual(len(result["cases"]),4)
        for text in result["cases"]:
            head,row=text.splitlines()
            self.assertEqual(int(head),n)
            self.assertIn(tuple(map(int,row.split())),feasible)

    def test_connected_multigraph(self):
        spec=contract([block(integer("n",2,100),integer("m",30,30)),
                       block(integer("u",1,"n"),integer("v",1,"n"),repeat="m"),
                       block(integer("s",1,"n"),integer("t",1,"n"))],
                      [{"op":"connected_undirected","n":"n","u":"u","v":"v"},
                       {"op":"different","a":"u","b":"v"},{"op":"different","a":"s","b":"t"}])
        result=generate(spec,2,10,size=5,mode="structured")
        self.assertEqual(len(result),10)
        for text in result:
            head,*rows,tail=text.splitlines()
            n,m=map(int,head.split())
            self.assertEqual((n,m),(5,30))
            self.assertEqual(len(rows),m)
            adj=[[] for _ in range(n+1)]
            for row in rows:
                a,b=map(int,row.split())
                self.assertTrue(1<=a<=n and 1<=b<=n and a!=b)
                adj[a].append(b)
                adj[b].append(a)
            seen={1}; todo=[1]
            while todo:
                for v in adj[todo.pop()]:
                    if v not in seen:
                        seen.add(v); todo.append(v)
            self.assertEqual(len(seen),n)
            a,b=map(int,tail.split())
            self.assertNotEqual(a,b)

    def test_words_and_long_decimal_byte_limit(self):
        spec=contract([block(integer("n",1,20)),block(word("files",alphabet="abc",min_length=1,max_length=8),repeat="n")],
                      [{"op":"unique","field":"files"}])
        for text in generate(spec,1,6,size=10,mode="structured"):
            head,*words=text.splitlines()
            self.assertEqual(len(words),int(head))
            self.assertEqual(len(set(words)),len(words))
            self.assertTrue(all(1<=len(x)<=8 and set(x)<=set("abc") for x in words))
        spec=contract([block(integer("n",1,2)),
                       block({"name":"value","kind":"decimal","max_digits":5000},repeat="n")],
                      [{"op":"input_bytes_max","value":10006}])
        cases=generate(spec,5,4,size=2,mode="stress")
        self.assertTrue(cases)
        for text in cases:
            head,*rows=text.splitlines()
            self.assertEqual(len(rows),int(head))
            self.assertLessEqual(len(text.encode("utf-8")),10006)
            self.assertTrue(all(x.lstrip("+-").isascii() and x.lstrip("+-").isdigit()
                                and 1<=len(x.lstrip("+-"))<=5000 for x in rows))
        self.assertTrue(any("9"*1000 in text or any(len(x.lstrip("+-"))==5000 for x in text.splitlines()) for text in cases))
        spec=contract([block(word("word",enum=["A"*100,"B"*100]))])
        self.assertEqual(set(generate(spec,0,2)),{"A"*100+"\n","B"*100+"\n"})

    def test_exhaustive_fixed_domain(self):
        spec=contract([block(integer("a",1,2),integer("b",-1,1))])
        result=generate_report(spec,1,8,mode="exhaustive")
        self.assertEqual(result["domain_size"],"6")
        self.assertEqual(result["cases"],["1 0\n","1 1\n","2 -1\n","2 0\n","2 1\n"])
        self.assertEqual(result["generated"],5)
        self.assertEqual(generate(spec,6,2,mode="exhaustive"),[])

    def test_polygon_optional_family(self):
        spec=contract([block(integer("n",1,100),integer("x",-100,100),integer("y",-100,100)),
                       block(integer("px",-100,100),integer("py",-100,100),repeat="n")])
        cases=generate(spec,1,6,size=20,mode="structured",family="polygon")
        self.assertEqual(len(cases),6)
        # Existing independent local polygon checker is used here only for
        # regression testing, never by the generation engine.
        from evaluation.validators import task10
        for text in cases:
            task10(text.splitlines())

    def test_resource_limits_and_impossible_contracts(self):
        spec=contract([block(integer("n",1,100)),block(integer("a",1,2,"n"))],
                      [{"op":"input_bytes_max","value":10}])
        self.assertEqual(generate(spec,1,4,size=20),[])
        for text in generate(spec,1,4,mode="stress"):
            self.assertLessEqual(len(text.encode()),10)
        bad=contract([block(integer("x",1,1))],[{"op":"different","a":"x","b":"x"}])
        report=generate_report(bad,0,2)
        self.assertFalse(report["cases"])
        self.assertTrue(report["failures"])
        spec["unsupported"]=["unknown constraint"]
        with self.assertRaises(GenerationError): generate(spec,0,1)
        spec["unsupported"]=[]
        spec["status"]="unverified"
        with self.assertRaises(GenerationError): generate(spec,0,1)
        spec["status"]="provisional"
        with self.assertRaises(GenerationError): generate(spec,0,1,mode="exhaustive")

    def test_generator_adapter(self):
        spec=contract([block(integer("a",1,100))])
        cases,info=generate_from_contract(spec,5,10)
        self.assertEqual(info["status"],"generated")
        self.assertEqual(info["validation"],"not_run")
        self.assertEqual(info["returned"],len(cases))
        cases,info=generate_from_contract(spec,5,1,size=8)
        self.assertIsNone(cases)
        self.assertEqual(info["status"],"generator_error")


if __name__=="__main__":
    unittest.main()
