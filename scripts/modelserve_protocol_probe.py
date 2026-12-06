"""Run an independently checked local coding protocol probe through ModelServe."""
import ast
import json
from pathlib import Path
import time
import urllib.request


def check(text, protocol):
    if protocol == "structured_replace":
        try:
            replacement = json.loads(text)
        except json.JSONDecodeError:
            return {"protocol_valid": False, "functional_candidate": None}
        if not isinstance(replacement, dict) or set(replacement) != {"old", "new"}:
            return {"protocol_valid": False, "functional_candidate": None}
        old, new = replacement["old"], replacement["new"]
        if old != "return total / count" or not isinstance(new, str) or not new.startswith("return "):
            return {"protocol_valid": False, "functional_candidate": None}
        proposed = new[7:]
    else:
        proposed = text.strip()
    try:
        tree = ast.parse(proposed, mode="eval")
    except SyntaxError:
        return {"protocol_valid": False, "functional_candidate": None}
    permitted = (
        ast.Expression, ast.BinOp, ast.Compare, ast.IfExp, ast.Name, ast.Load, ast.Constant,
        ast.Div, ast.FloorDiv, ast.Eq, ast.NotEq, ast.UnaryOp, ast.USub, ast.Not,
        ast.BoolOp, ast.Or, ast.And,
    )
    if any(type(node) not in permitted for node in ast.walk(tree)):
        return {"protocol_valid": False, "functional_candidate": None}
    if any(node.id not in {"total", "count"} for node in ast.walk(tree) if isinstance(node, ast.Name)):
        return {"protocol_valid": False, "functional_candidate": None}
    code = compile(tree, "<local diagnostic>", "eval")
    passed = []
    for total, count, expected in [(10, 2, 5), (3, 2, 1.5), (10, 0, 0), (-6, 2, -3)]:
        try:
            actual = eval(code, {"__builtins__": {}}, {"total": total, "count": count})
        except (ArithmeticError, TypeError, NameError):
            actual = None
        passed.append(actual == expected)
    return {"protocol_valid": True, "functional_candidate": all(passed), "checks_passed": sum(passed),
            "checks_total": len(passed)}


def main():
    out = Path("outputs/modelserve-probe.json")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    cases = (
        ("expression", "Output only the Python expression to put after return."),
        ("structured_replace", 'Output one JSON object with string keys "old" and "new". '
         'The old field must be the exact original return statement without indentation. '
         'The new field must be the full replacement return statement without indentation.'),
    )
    records = []
    for protocol, format_rule in cases:
        body = {"model": "qwen-local", "temperature": 0, "max_tokens": 128, "messages": [
            {"role": "user", "content": "Fix this Python function. For zero count return 0. "
             "For all other counts preserve total / count. " + format_rule +
             "\n\ndef average(total, count):\n    return total / count\n"}
        ]}
        started = time.perf_counter()
        request = urllib.request.Request("http://127.0.0.1:19601/v1/chat/completions",
                                         data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json"})
        with opener.open(request, timeout=60) as response:
            reply = json.load(response)
        text = reply["choices"][0]["message"]["content"]
        records.append({"protocol": protocol, "request": body, "response": reply,
                        "duration_seconds": round(time.perf_counter() - started, 3),
                        "score": check(text, protocol)})
        out.write_text(json.dumps({"scope": "synthetic coding protocol diagnostic",
                                   "endpoint": "local ModelServe", "attempts": records},
                                  ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
