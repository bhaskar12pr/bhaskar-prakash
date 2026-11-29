"""Parse RTL with pyslang and report top modules, ports and parameters.

    python -m python_for_soc_verification.rtl_inspect rtl/*.v

Exits non-zero if slang reports any error.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

import pyslang
from pyslang import ast, syntax


@dataclass
class Port:
    name: str
    direction: str
    width: int


@dataclass
class Module:
    name: str
    parameters: dict[str, str] = field(default_factory=dict)
    ports: list[Port] = field(default_factory=list)

    def port(self, name: str) -> Port:
        return next(p for p in self.ports if p.name == name)


@dataclass
class InspectResult:
    modules: dict[str, Module]
    errors: int
    warnings: int
    report: str


def inspect_rtl(files: Iterable[str | Path]) -> InspectResult:
    comp = ast.Compilation()
    for f in files:
        comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f)))

    diags = comp.getAllDiagnostics()
    errors = sum(1 for d in diags if d.isError())
    report = pyslang.DiagnosticEngine.reportAll(comp.sourceManager, diags)

    modules: dict[str, Module] = {}
    for inst in comp.getRoot().topInstances:
        body = inst.body
        mod = Module(name=inst.name)
        for p in body.parameters:
            if not p.isLocalParam:
                mod.parameters[p.name] = str(p.value)
        for port in body.portList:
            direction = str(port.direction).split(".")[-1].lower()
            mod.ports.append(Port(port.name, direction, port.type.bitWidth))
        modules[mod.name] = mod
    return InspectResult(modules, errors, len(diags) - errors, report)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--json", action="store_true", help="print JSON instead of text")
    args = ap.parse_args(argv)

    res = inspect_rtl(args.files)
    if res.report:
        print(res.report, file=sys.stderr)
    if args.json:
        print(json.dumps({k: asdict(v) for k, v in res.modules.items()}, indent=2))
    else:
        for m in res.modules.values():
            params = ", ".join(f"{k}={v}" for k, v in m.parameters.items())
            print(f"module {m.name} #({params})")
            for p in m.ports:
                print(f"  {p.direction:<6} [{p.width:>3}] {p.name}")
    print(f"{res.errors} error(s), {res.warnings} warning(s)", file=sys.stderr)
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
