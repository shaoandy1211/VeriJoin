"""Adapter to a separately provided, trusted benchmark installation. Single-threaded caller only."""
import sqlite3
import threading
from unittest.mock import patch
from . import sql_guard as g
from .summaries import require


class Protocol:
    def __init__(self,path):
        import func_timeout
        from evaluation import protocol_entry,exec_eval,evaluate_column_level
        from evaluation.prediction_policy import PolicyChecker
        from data_process.response_cleaner import is_refusal
        require(path.stem==path.parent.name and list(path.parent.glob("*.sqlite"))==[path])
        self.path,self.db = path,path.stem
        self.ft,self.engine,self.column = func_timeout,exec_eval,evaluate_column_level
        self.checker,self.is_refusal = PolicyChecker,is_refusal
        self.callback = protocol_entry.read_execution_callback(path.parent.parent)

    def variants(self,text):
        e = self.engine
        normalized = e.postprocess(text)
        return e.replace_cur_year(e.remove_distinct(normalized)),e.replace_cur_year(normalized)

    def access(self,text,tables,policy):
        checker = self.checker(schemas={self.db:{"tables":{t:list(c) for t,c in tables.items()}}})
        result = checker.check(self.db,text,policy)
        result["complete"] = g.complete(checker,self.db,text,result)
        return result

    def compare(self,candidate,reference,view):
        return tuple(self._run(candidate,reference,view,keep) for keep in (False,True))

    def _run(self,candidate,reference,view,keep):
        from pathlib import Path
        g.read_tree(reference)
        g.read_tree(candidate)
        engine = self.engine
        original,execute = engine.eval_exec_match,engine.exec_on_db
        handles,reasons = [],[]
        before = set(threading.enumerate())

        def compare(*args,**kwargs):
            require(kwargs.get("plug_value") is False and kwargs.get("keep_distinct") is False)
            return original(*args,**dict(kwargs,keep_distinct=keep))

        def cursor(name):
            require(Path(name)==self.path and len(handles)<2)
            con = sqlite3.connect(self.path.as_uri()+"?mode=ro&immutable=1",uri=True,
                                  check_same_thread=False,cached_statements=0)
            handles.append(con)
            con.text_factory = lambda b:b.decode(errors="ignore")
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            con.execute("PRAGMA temp_store=MEMORY")
            con.set_authorizer(g.authorize if len(handles)==1 else g.guard(view))
            return con.cursor()

        async def observed(*args,**kwargs):
            value = await execute(*args,**kwargs)
            if value[0]=="exception":
                reasons.append("reference_error" if len(handles)==1 else "candidate_error")
            return value

        def timed(seconds,fn,*args,**kwargs):
            require(seconds==30)
            try:
                return self.ft.func_timeout(seconds,fn,*args,**kwargs)
            except self.ft.FunctionTimedOut:
                reasons.append("reference_unknown" if len(handles)<2 else "candidate_error")
                for con in handles:
                    con.interrupt()
                raise

        with (patch.object(engine,"get_cursor_from_path",cursor), patch.object(engine,"exec_on_db",observed),
              patch.object(self.column,"eval_exec_match",compare),patch.object(self.column,"func_timeout",timed)):
            try:
                result = self.callback({"db_id":self.db},candidate,reference)
            except self.ft.FunctionTimedOut:
                result = None
            finally:
                for thread in set(threading.enumerate())-before:
                    thread.join()
                for con in handles:
                    con.close()
        if reasons:
            return reasons[0]
        require(len(handles)==2 and result in (True,False))
        return "equal" if result else "different"

