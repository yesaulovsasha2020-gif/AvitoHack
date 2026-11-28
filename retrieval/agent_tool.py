"""Compact retrieval tool for the Cold Start LLM agent. No external API calls."""
import json
from .rag import CountertestSearch

_searcher = None

def search_countertests(statement: str, top_k: int = 3, tests_per_task: int = 2,
                        max_input_chars: int = 350, max_result_chars: int = 3500):
    global _searcher
    if not 1 <= top_k <= 10 or not 1 <= tests_per_task <= 5:
        raise ValueError("Invalid search limits")
    if not 1 <= max_input_chars <= 2000 or not 500 <= max_result_chars <= 20000:
        raise ValueError("Invalid character budget")
    if not statement.strip():
        raise ValueError("Empty statement")
    if _searcher is None:
        _searcher = CountertestSearch()
    result = []
    for task in _searcher.search(statement, top_k, tests_per_task, max_input_chars):
        item = {k: task[k] for k in ("id", "title", "url", "tags", "similarity")}
        item["search_mode"] = task.get("search_mode","embedding")
        if task.get("embedding_max_tokens") is not None:
            item["embedding_max_tokens"] = task["embedding_max_tokens"]
        item["source_statement_excerpt"] = task["statement"][:350]
        item["source_input_excerpt"] = task["input_spec"][:250]
        item["countertests"] = []
        if len(json.dumps(result+[item],ensure_ascii=False)) > max_result_chars:
            break
        result.append(item)
        for t in task["countertests"]:
            case = {k:t[k] for k in ("id","verdict","input","expected","actual","checker")}
            item["countertests"].append(case)
            if len(json.dumps(result,ensure_ascii=False)) > max_result_chars:
                item["countertests"].pop()
                break
    return result
