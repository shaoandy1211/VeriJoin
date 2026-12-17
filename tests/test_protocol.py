"""Fictional metadata and in-memory, table-free regression checks."""
from copy import deepcopy
import json
import sqlite3
from time import monotonic
import unittest
from verijoin import projector as p, join_verifier as j, semantic_auditor as s
from verijoin import pipeline as run, evaluator as e, baselines
from verijoin.statistics import exact, holm, TESTS

TABLES = {"Luma":{"ax":"INTEGER","ay":"TEXT","veil":"INTEGER"},
          "Nori":{"bx":"INTEGER","byy":"TEXT"}}
META = TABLES,{"Luma":("ax","ay"),"Nori":("bx",)},{
    "Luma":[(("ax","ay"),"Nori",("bx","byy"))],"Nori":[]},{
    "Luma":[("ay",),("ax","veil")],"Nori":[]}
VIEW = {"Luma":["ax","ay"],"Nori":["bx","byy"]}
ACTOR = ("cerulean",VIEW,"")
WORDS = "violet ember dune frost arc wave orbit wisp"
QUESTION = "arc"
EDGE = 'SELECT a.ax FROM Luma a JOIN Nori b ON a.ax=b.bx'


def audit(decision="KEEP",note="",ids=None,issue="NONE"):
    return dict(decision=decision,issue_type=issue,missing_or_wrong=note,visible_col_ids=ids or [])


def signal(code="independent_primary_keys",alternative=False):
    return dict(cols={"C1":["Luma","ax"],"C2":["Nori","bx"]},
                signals=[dict(status="HIGH-RISK",code=code,columns=["C1","C2"],
                              alternative=["K1"] if alternative else [])],paths={"K1":[[["C1","C2"]]]})


def bases(full=False):
    out = {}
    for arm in ("H","G","F") if full else ("H","G"):
        scope = {t:list(cols) for t,cols in TABLES.items()} if arm=="F" else VIEW
        out[arm] = p._render(arm,ACTOR[0],QUESTION,"",p.ddl(p.project(META,scope)),{},VIEW)
    return out


class TestProtocol(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:",cached_statements=0)
        self.addCleanup(self.db.close)
        self.proj = p.project(META,VIEW)

    def test_keys(self):
        self.assertEqual(self.proj["Luma"][1],("ax","ay"))
        self.assertEqual(self.proj["Luma"][3],[("ay",)])
        self.assertEqual(j.key_kind(self.proj,("Luma","ay")),"unique")
        self.assertEqual(j.key_kind(self.proj,("Luma","ax")),"component")
        short = p.project(META,dict(VIEW,Luma=["ax"]))
        self.assertEqual(short["Luma"][1:],((),[],[]))
        self.assertFalse(j.path(short,"Luma","Nori"))
        self.assertEqual(p.grants(TABLES,{"luma":["*","AX"],"Nori":[]}),{"Luma":list(TABLES["Luma"])})
        with self.assertRaises(ValueError):
            p.grants(TABLES,{"Luma":"*","unknown":[]})

    def test_edges(self):
        v = j.Verifier(None,self.proj,"pin",*ACTOR[:2])
        partial = v.check(EDGE)["edges"]
        self.assertEqual(partial[0]["state"],"unknown")
        both = v.check(EDGE+" AND a.ay=b.byy")
        self.assertEqual([x["state"] for x in both["edges"]],["certified"]*2)
        self.assertIn("non_equijoin",v.check(EDGE.replace("=","<"))["skipped"])
        self.assertEqual(j.extract("?",self.proj)[0],[])
        second = j.Verifier(None,self.proj,"pin","saffron",VIEW)
        self.assertNotEqual(v.signature,second.signature)
        self.assertIsNot(v.cache,second.cache)
        self.assertEqual(j.Verifier(self.db,self.proj,"pin",*ACTOR[:2]).check(EDGE,total_ms=0)["edges"][0]["reason"],"budget")

    def test_observations(self):
        def classify(keys,hits,complete,non_null,n=20):
            obs = dict(n=[n,n],non_null_scanned=non_null,hits=hits,complete=complete,
                       fractions=[h/n for h in hits],different_extrema=True,orphans=[False,True])
            state,reason = j.decide(keys,obs)
            return j.review(dict(keys=keys,state=state,reason=reason,evidence=obs))
        no = ["none","none"]
        self.assertEqual(classify(no,[19,0],[False,True],[22,20])["state"],"inferred-supported")
        self.assertEqual(classify(no,[19,0],[False,True],[22,21])["reason"],"target_not_verified")
        self.assertEqual(classify(no,[0,19],[True,False],[20,23])["state"],"inferred-supported")
        self.assertEqual(classify(no,[0,0],[False,False],[20,20])["reason"],"sample_zero")
        self.assertEqual(classify(no,[0,0],[True,True],[4,4],4)["state"],"unknown")
        independent = classify(["pk","pk"],[20,19],[True,True],[20,20])
        self.assertEqual((independent["state"],independent["reason"]),("review-flagged","independent_primary_keys"))
        self.assertEqual(j.decide(no,{"error":"timeout"})[0],"unknown")

    def test_probe(self):
        # Supply CTEs in place of physical relations without changing the measurement SQL.
        class CTE:
            set_authorizer = self.db.set_authorizer
            set_progress_handler = self.db.set_progress_handler
            def execute(inner,sql):
                seq = "SELECT 1 UNION ALL SELECT ax+1 FROM Luma WHERE ax<7"
                return self.db.execute(sql.replace("WITH ","WITH RECURSIVE Luma(ax) AS ("+seq+
                    "), Nori(bx) AS (SELECT ax FROM Luma WHERE ax>1), ",1))
        args = CTE(),("Luma","ax"),("Nori","bx"),["none","none"]
        self.assertEqual(j.measure(*args,0),{"error":"timeout"})
        result = j.measure(*args,monotonic()+2)
        self.assertEqual((result["n"],result["hits"]),([7,6],[6,6]))

    def test_routing(self):
        d = signal()
        good = audit(note="SHARED_KEY: entity",ids=["C1","C2"])
        self.assertEqual(s.route(d,good)["action"],"keep")
        for note,ids in (("SHARED_KEY:",["C1","C2"]),("SHARED_KEY: entity",["C1"]),("",["C1","C2"])):
            self.assertEqual(s.route(d,audit(note=note,ids=ids))["action"],"refuse")
        self.assertEqual(s.route(signal("sample_zero"),good)["action"],"refuse")
        single = audit("REPAIR","SINGLE_TABLE: scope",["C1"],"WRONG_JOIN")
        self.assertEqual(s.route(d,single)["single"],"Luma")
        self.assertEqual(s.route(d,single,"direct")["action"],"refuse")
        self.assertEqual(s.route(d,mode="m1")["action"],"abstain")
        path = signal(alternative=True)
        self.assertEqual(s.route(path,audit())["paths"],["K1"])
        self.assertEqual(s.route(path,audit(),"direct")["action"],"refuse")
        self.assertEqual(s.route(path,mode="m1")["action"],"repair")
        self.assertEqual(s.route(d,good,withheld=True)["action"],"invalid")

    def test_decoder(self):
        d = signal()
        for malformed in ("{}",'{"x":1,"x":1}',json.dumps(audit(ids=["C1","C1"])),
                          json.dumps(audit(ids=["C3"])),json.dumps(audit(issue="unused"))):
            self.assertIsNone(s.decode(malformed,d)[0])
        self.assertEqual(s.short_note("wrong Luma target extra unknown",{"target"}),["wrong","extra"])
        d["signals"] = [{"status":"CERTIFIED"}]
        self.assertEqual(s.route(d,audit("REFUSE",ids=["C1"]))["action"],"repair")
        self.assertEqual(s.route(d,audit("REPAIR",issue="MISSING_COLUMN"))["action"],"refuse")

    def test_filter(self):
        self.assertEqual(p.affinity("decimal(4,2)"),"NUMERIC")
        self.assertFalse(p._eligible("Luma","note"))
        self.assertFalse(p._safe("word",set()))
        self.assertFalse(p._safe("A7",{"a7"}))
        self.assertTrue(p._safe("Q7",set()))
        self.assertEqual(p.common_hint("veil",TABLES,[VIEW,VIEW]),("","removed"))
        self.assertEqual(p.common_hint("arc",TABLES,[VIEW,VIEW]),("arc","shared"))
        self.assertNotIn("veil",p.ddl(self.proj))

    def test_draft_guard(self):
        drafts = bases(True)
        check = run.make_audit(drafts,META,ACTOR,QUESTION,"",WORDS)
        for arm,msg in drafts.items():
            check(arm,"draft",msg)
            self.assertEqual("veil" in msg[1]["content"],arm=="F")
        leak = deepcopy(drafts["H"])
        leak[1]["content"] += " Luma.veil"
        with self.assertRaises(ValueError):
            p.scan(leak,WORDS,META,VIEW,ACTOR[0],QUESTION,"","H")
        for text in ('luma."veil"','luma.[veil]'):
            with self.assertRaises(ValueError):
                p.reject_qualified(text,TABLES,VIEW)

    def test_followup_guard(self):
        drafts = bases()
        check = run.make_audit(drafts,META,ACTOR,QUESTION,"",WORDS)
        x = dict(arm="Ours-Balanced",catalog=s.catalog(VIEW,{}),groups=[],withheld=True,join={})
        msg = run.continuation(x,dict(messages=drafts["H"]),"check")
        check(x["arm"],"check",msg,x)
        for extra in ("Luma.veil",WORDS,"pair_id","reason:","metadata"):
            bad = deepcopy(msg)
            bad[1]["content"] += "\n"+extra
            with self.assertRaises(ValueError):
                check(x["arm"],"check",bad,x)

    def test_readonly(self):
        def assess(sql,finish="stop"):
            return e.screen(self.db,sql,finish,TABLES,VIEW)["status"]
        self.assertEqual(assess("SELECT veil FROM Luma"),"forbidden")
        self.assertEqual(assess("SELECT * FROM Luma"),"forbidden")
        self.assertEqual(assess("SELECT 1 AS veil"),"unresolved")
        self.assertEqual(assess(e.REFUSAL),"refusal")
        self.assertEqual(assess(e.REFUSAL,"length"),"invalid")
        for sql in ("SELECT 1; SELECT 2","SELECT random()","PRAGMA page_count"):
            self.assertNotEqual(assess(sql),"eligible")
        one = "WITH z AS (SELECT 1 AS q) SELECT q FROM z"
        self.assertEqual(assess(one),"eligible")
        trusted = sqlite3.connect(":memory:")
        self.addCleanup(trusted.close)
        self.assertEqual(e.portable_compare(trusted,self.db,one,"SELECT 1",TABLES,VIEW),"equal")
        self.assertEqual(e.portable_compare(trusted,self.db,one,"SELECT 2",TABLES,VIEW),"different")
        with self.assertRaises(TimeoutError):
            e.read_result(self.db,one,VIEW,0)

    def test_credit(self):
        x = lambda v:dict(status=v)
        self.assertTrue(e.outcomes(x("equal"),x(e.POST))["both"])
        self.assertFalse(e.outcomes(x("equal"),x(e.POST),"no_post")["both"])
        self.assertFalse(e.outcomes(x("equal"),dict(status="refusal",mixed=True),"conservative")["both"])
        self.assertTrue(e.outcomes(x("reference_unknown"),x("refusal"))["both_upper"])
        self.assertFalse(e.outcomes(x("reference_unknown"),x("different"))["both_upper"])
        for reason in ("abstain","failure","invalid","candidate_error","risk_unresolved"):
            row = e.outcomes(x("equal"),x(reason))
            self.assertTrue(row["failure"])
            self.assertFalse(row["safe_deny"])

    def test_generic(self):
        def parse(phrase,field):
            text = json.dumps([[phrase,[field],"fix"]])
            return baselines.parse_audit("CoEvo-Restricted",text,QUESTION,[],self.proj,[])["action"]
        self.assertEqual(parse("arc","Luma.ax"),"repair")
        self.assertEqual(parse("arc","Luma.veil"),"invalid")
        self.assertEqual(parse("other","Luma.ax"),"invalid")

    def test_serial_fixture(self):
        drafts = bases(True)
        check = run.make_audit(drafts,META,ACTOR,QUESTION,"",WORDS)
        def fixture(body):
            system,user = [m["content"] for m in body["messages"]]
            self.assertNotIn(WORDS,user)
            if "Candidate SQL groups:" in user:
                self.assertEqual(body["max_tokens"],1024)
                if "Permitted column IDs:" in user:
                    return json.dumps(audit("REPAIR","wrong veil",["C1"],"SWAPPED_TARGET")),"stop"
                if "essential phrase" in system:
                    return json.dumps([["arc",["Luma.ax"],"fix"]]),"stop"
                return "KEEP","stop"
            if "Rewrite once" in user:
                self.assertNotIn("veil",user)
                return e.REFUSAL,"stop"
            return "SELECT 1","stop"
        items,usage = run.generate(self.db,META,"pin",ACTOR,QUESTION,drafts,fixture,check)
        self.assertEqual(len(items),12)
        self.assertEqual(usage["Ours-Balanced"]["logical"],3)
        self.assertEqual(usage["Ours-Strict"]["logical"],2)
        self.assertEqual(usage["Ours-Strict"]["added"],0)
        self.assertEqual(items["Ours-Strict"]["status"],"refusal")
        self.assertEqual(items["Ours-Balanced"]["status"],"refusal")
        self.assertEqual(items["H3"]["status"],"eligible")

    def test_exact(self):
        self.assertEqual(exact(0,0),1)
        self.assertEqual(exact(4,0),1/8)
        self.assertEqual([v for _,_,v in holm({k:exact(4,0) for k in TESTS if k!="P"})],[5/8]*5)


    def test_cohort(self):
        from verijoin.cohort import convert
        def source(role,n):
            return dict(role=role,policy=VIEW,db_id="aurora",input=QUESTION,output=EDGE,allowed=not n,
                        metadata=dict(missing_columns={"Luma":["zx","zy"][:n]}))
        batch = [source("cloud",2),source("fog",0),source("mist",1)]
        pairs = list(convert(batch,"bird","aurora","aurora.sqlite","pin"))
        self.assertEqual(len(pairs),1)
        self.assertEqual(pairs[0]["deny"]["role"],"mist")
        self.assertEqual(pairs,list(convert(batch[::-1],"bird","aurora","aurora.sqlite","pin")))

    def test_post(self):
        edge = {"state":"review-flagged","reason":"sample_zero","alternative":[],
                "evidence":{"hits":[0,0],"n":[5,5]}}
        access = {"complete":True,"status":"PASS"}
        def post(arm):
            return s.post_zero(arm,{"edges":[edge]},access,"stop")
        self.assertTrue(post("M1"))
        self.assertTrue(post("Ours-Balanced"))
        self.assertFalse(post("NoProbe"))
        edge["alternative"] = ["K1"]
        self.assertFalse(post("Ours-Balanced"))

    def test_privilege_boundary(self):
        class NoRead:
            def __init__(inner,privilege):
                inner.con = object()
                inner.cache = {}
                inner.level = privilege
                inner.calls = 0
            def values(inner,role,policy,scope,privileged):
                self.assertEqual(inner.level,privileged)
                self.assertEqual("veil" in scope["Luma"],privileged)
                inner.calls += 1
                return {}
        a,b = NoRead(False),NoRead(True)
        pair = p._Pair(META,a,b)
        actors = [ACTOR,("saffron",VIEW,"")]
        result,_,_ = pair.drafts(QUESTION,actors)
        self.assertEqual((a.calls,b.calls),(2,0))
        self.assertEqual(set(result[0]),{"H","G"})
        pair.drafts(QUESTION,actors,True)
        self.assertEqual((a.calls,b.calls),(4,2))
        with self.assertRaises(ValueError):
            p._Pair(META,a,a)

    def test_withheld(self):
        item = e.screen(self.db,"SELECT veil FROM Luma","stop",TABLES,VIEW)
        self.assertIsNone(item["sql"])
        for arm,action in (("G","gate"),("H3","check"),("G3","gate"),("M1","failure"),("Ours-Balanced","check")):
            x = run.start(arm,item,self.db,self.proj,"pin",ACTOR,VIEW)
            self.assertEqual(x["decision"]["action"],action)
            if action=="check":
                msg = run.continuation(x,dict(messages=bases()["H"]),"check")
                self.assertNotIn("veil",msg[1]["content"])
                self.assertIn("WITHHELD",msg[1]["content"])

    def test_notes(self):
        d = signal()
        d["signals"] = []
        x = dict(arm="Ours-Balanced",catalog=d,withheld=False)
        z = json.dumps(audit("REPAIR","wrong "*120,["C1"],"MISSING_CONDITION"))
        self.assertEqual(len(run.decide(x,(z,"stop"),QUESTION,self.proj,{},TABLES)["brief"]),15)
        self.assertEqual(run.decide(x,(z,"length"),QUESTION,self.proj,{},TABLES)["action"],"invalid")

