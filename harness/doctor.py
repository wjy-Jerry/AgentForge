"""Read-only runtime readiness check. No provider request by default."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import sqlite3

from pydantic import BaseModel

from app.config import get_settings
from harness.model_gateway import MeteredAdapter, Pricing
from harness.sandbox import DockerExecutor


class ProbeResponse(BaseModel):
    status: str


def diagnose(probe_model=False):
    settings = get_settings()
    result = {"langgraph": importlib.metadata.version("langgraph"), "sqlite": sqlite3.sqlite_version,
              "provider_key_present": settings.has_openai_key,
              "model_roles_configured": all((settings.design_model, settings.code_model, settings.test_model))}
    with sqlite3.connect(":memory:") as db:
        try:
            db.execute("CREATE VIRTUAL TABLE check_fts USING fts5(text)")
            result["fts5"] = True
        except sqlite3.OperationalError:
            result["fts5"] = False
    try:
        result["docker"] = {"ready": True, "image_id": DockerExecutor().probe()}
    except (OSError, RuntimeError) as error:
        result["docker"] = {"ready": False, "reason": str(error) if type(error) is RuntimeError else type(error).__name__}
    try:
        catalog = Pricing.configured()
        result["pricing"] = {"configured": catalog is not None, "version": catalog.version if catalog else None}
    except (OSError, ValueError) as error:
        result["pricing"] = {"configured": False, "error_class": type(error).__name__}
    if probe_model:
        result["provider_probe"] = {"ok": False, "reason": "missing_key_or_model"}
        if result["provider_key_present"] and result["model_roles_configured"]:
            model = MeteredAdapter(settings.model_copy(update={"llm_strict": True}), 2, lambda *_: None)
            try:
                answer = model.generate_json(system="Return a JSON object with status set to ok.",
                                             user="Health probe.", schema=ProbeResponse, metadata={"node_id": "design"})
                result["provider_probe"] = {"ok": answer.status == "ok", "usage": model.usage()}
            except Exception as error:
                result["provider_probe"] = {"ok": False, "error_class": type(error).__name__, "usage": model.usage()}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-model", action="store_true", help="Explicitly send one small provider probe.")
    parser.add_argument("--require-docker", action="store_true")
    args = parser.parse_args()
    result = diagnose(args.probe_model)
    print(json.dumps(result, indent=2))
    if (args.require_docker and not result["docker"]["ready"]) or (
            args.probe_model and not result["provider_probe"]["ok"]):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
