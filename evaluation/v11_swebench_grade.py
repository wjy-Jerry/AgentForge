"""Run the optional official grader with offline, capability-restricted test containers."""
from __future__ import annotations

import runpy
from importlib.metadata import version
from unittest.mock import patch


def main():
    # The official harness retains its image, test script, results parser and grading rules.
    if version("swebench") != "4.1.0":
        raise RuntimeError("This evaluation wrapper requires swebench 4.1.0.")
    from docker.models.containers import ContainerCollection

    create = ContainerCollection.create

    def isolated(collection, *args, **options):
        options.update(network_disabled=True, network_mode="none", cap_drop=["ALL"], cap_add=[],
                       security_opt=["no-new-privileges:true"], pids_limit=128, mem_limit="2g",
                       nano_cpus=2_000_000_000, privileged=False, init=True)
        return create(collection, *args, **options)

    with patch.object(ContainerCollection, "create", isolated):
        runpy.run_module("swebench.harness.run_evaluation", run_name="__main__")


if __name__ == "__main__":
    main()
