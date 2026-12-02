"""Elaborated-design database for SystemVerilog, built on pyslang.

pyslang wraps slang, a complete IEEE 1800-2017/2023 compiler front end, so
it handles packages, interfaces and modports, interface arrays, generate
blocks, parameterized types, macros/includes and SVA. This module turns the
elaborated design into plain Python data that tests and scripts can query:

    db = DesignDB.from_filelist("rtl/mini_soc/files.f")
    db.errors                              # 0
    db.find("sram_slave")                  # every instance, after generate
    db.instance("mini_soc_top.g_sram[3].u_sram").parameters["LATENCY"]  # '5'
    db.types["soc_pkg::req_t"].fields      # [('addr', 32), ('wdata', 32), ...]
    db.fsms                                # enum-typed flops and their states
    db.assertions                          # (instance path, label) of every SVA

CLI:
    python -m python_for_soc_verification.design_db rtl/mini_soc/files.f --all
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Mapping

import pyslang
from pyslang import analysis, ast, parsing, syntax


# ----------------------------------------------------------------- records
@dataclass
class Diagnostic:
    code: str
    severity: str          # "error" | "warning"
    message: str
    file: str
    line: int

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: {self.severity}: {self.message} [{self.code}]"


@dataclass
class Port:
    name: str
    direction: str
    type: str
    width: int


@dataclass
class Instance:
    path: str
    definition: str
    kind: str                                   # "module" | "interface"
    parameters: dict[str, str] = field(default_factory=dict)
    ports: list[Port] = field(default_factory=list)

    @property
    def depth(self) -> int:
        return self.path.count(".")


@dataclass
class TypeInfo:
    name: str                                   # "pkg::name"
    kind: str                                   # "enum" | "struct" | "alias"
    width: int
    fields: list[tuple[str, int]] = field(default_factory=list)    # struct
    values: dict[str, int] = field(default_factory=dict)            # enum


@dataclass
class Fsm:
    instance: str
    variable: str
    enum_type: str
    states: list[str]


@dataclass
class Assertion:
    instance: str
    label: str


# ---------------------------------------------------------------- database
class DesignDB:
    def __init__(self, compilation: ast.Compilation, source_manager: pyslang.SourceManager):
        self._comp = compilation
        self._sm = source_manager
        self.diagnostics = self._collect_diagnostics()
        self.instances: list[Instance] = []
        self.fsms: list[Fsm] = []
        self.assertions: list[Assertion] = []
        self.procedural_blocks: dict[str, dict[str, int]] = {}   # definition -> kind -> count
        self._walk()
        self.types = self._collect_types()

    # ---------------------------------------------------------- loading
    @classmethod
    def from_files(
        cls,
        files: Iterable[str | Path],
        include_dirs: Iterable[str | Path] = (),
        defines: Mapping[str, object] | None = None,
        top: str | None = None,
        params: Mapping[str, object] | None = None,
    ) -> "DesignDB":
        """``params`` overrides top-level parameters, like a simulator's -G."""
        pp = parsing.PreprocessorOptions()
        pp.additionalIncludePaths = [str(d) for d in include_dirs]
        pp.predefines = [f"{k}={v}" for k, v in (defines or {}).items()]
        opts = [pp]
        if top or params:
            co = ast.CompilationOptions()
            if top:
                co.topModules = {top}
            if params:
                co.paramOverrides = [f"{k}={v}" for k, v in params.items()]
            opts.append(co)
        bag = pyslang.Bag(opts)
        sm = pyslang.SourceManager()
        comp = ast.Compilation(bag)
        for f in files:
            comp.addSyntaxTree(syntax.SyntaxTree.fromFile(str(f), sm, bag))
        return cls(comp, sm)

    @classmethod
    def from_text(cls, *sources: str, **kwargs) -> "DesignDB":
        """Compile SystemVerilog given as strings (handy in tests)."""
        sm = pyslang.SourceManager()
        comp = ast.Compilation()
        for i, text in enumerate(sources):
            comp.addSyntaxTree(syntax.SyntaxTree.fromText(text, sm, f"source{i}.sv"))
        return cls(comp, sm)

    @classmethod
    def from_filelist(cls, path: str | Path, root: str | Path | None = None, **kwargs) -> "DesignDB":
        """Read a simulator-style .f file (+incdir+, +define+, -f, file paths).
        Relative paths resolve against ``root`` (default: current directory)."""
        files, incdirs, defines = parse_filelist(path, root)
        defines.update(kwargs.pop("defines", {}) or {})
        return cls.from_files(files, incdirs, defines, **kwargs)

    # ---------------------------------------------------------- queries
    @property
    def errors(self) -> int:
        return sum(d.severity == "error" for d in self.diagnostics)

    @property
    def warnings(self) -> int:
        return sum(d.severity == "warning" for d in self.diagnostics)

    @property
    def tops(self) -> list[str]:
        return [i.name for i in self._comp.getRoot().topInstances]

    def instance(self, path: str) -> Instance:
        for i in self.instances:
            if i.path == path:
                return i
        raise KeyError(path)

    def find(self, definition: str) -> list[Instance]:
        return [i for i in self.instances if i.definition == definition]

    def definitions(self) -> dict[str, int]:
        """Definition name -> number of instances."""
        out: dict[str, int] = {}
        for i in self.instances:
            out[i.definition] = out.get(i.definition, 0) + 1
        return out

    def has_diagnostic(self, code: str) -> bool:
        return any(d.code == code for d in self.diagnostics)

    def hierarchy(self) -> str:
        """Indented instance tree. Generate-block scopes are shown as part of
        the instance name, e.g. ``g_sram[3].u_sram``."""
        paths = {i.path for i in self.instances}
        lines = []
        for i in sorted(self.instances, key=lambda x: _natural_key(x.path)):
            parent = _parent_instance(i.path, paths)
            name = i.path[len(parent) + 1:] if parent else i.path
            level = 0
            p = parent
            while p:
                level += 1
                p = _parent_instance(p, paths)
            params = ", ".join(f"{k}={v}" for k, v in i.parameters.items())
            tag = " (interface)" if i.kind == "interface" else ""
            lines.append(f"{'  ' * level}{name}: {i.definition}{tag}" + (f" #({params})" if params else ""))
        return "\n".join(lines)

    # ---------------------------------------------------------- internals
    def _collect_diagnostics(self) -> list[Diagnostic]:
        """Compilation diagnostics plus slang's analysis pass (multiple or
        mixed drivers, and other dataflow checks)."""
        engine = pyslang.DiagnosticEngine(self._sm)
        diags = list(self._comp.getAllDiagnostics())
        if not any(d.isError() for d in diags):
            self._comp.freeze()
            try:
                am = analysis.AnalysisManager()
                am.analyze(self._comp)
                diags += list(am.getDiagnostics())
            finally:
                self._comp.unfreeze()
        out = []
        for d in diags:
            loc = d.location
            try:
                fname, line = self._sm.getFileName(loc), self._sm.getLineNumber(loc)
            except Exception:  # diagnostics without a location
                fname, line = "<unknown>", 0
            out.append(Diagnostic(
                code=_diag_code(d.code),
                severity=_severity(engine, d),
                message=engine.formatMessage(d),
                file=fname,
                line=line,
            ))
        return out

    def _walk(self) -> None:
        def visit(sym):
            # Generate branches that are not taken (if/case generate) still
            # appear in slang's tree; skip them and everything inside.
            if isinstance(sym, ast.GenerateBlockSymbol) and sym.isUninstantiated:
                return ast.VisitAction.Skip
            if isinstance(sym, ast.InstanceSymbol):
                self.instances.append(_instance(sym))
            elif isinstance(sym, ast.ProceduralBlockSymbol):
                self._record_procedural_block(sym)
            return True

        self._comp.getRoot().visit(visit)

    def _record_procedural_block(self, pb) -> None:
        inst = pb.parentScope.containingInstance
        kind = str(pb.procedureKind).split(".")[-1]
        defn = inst.definition.name if hasattr(inst, "definition") else "?"
        counts = self.procedural_blocks.setdefault(defn, {})
        counts[kind] = counts.get(kind, 0) + 1

        # A flop whose type is an enum is treated as an FSM state register.
        seen: set[str] = set()

        def visit(e):
            if type(e).__name__ == "ConcurrentAssertionStatement":
                label = e.syntax.label
                self.assertions.append(Assertion(
                    instance=inst.hierarchicalPath,
                    label=label.name.valueText if label else "<unnamed>",
                ))
            elif kind == "AlwaysFF" and isinstance(e, ast.AssignmentExpression):
                lhs = e.left
                while not isinstance(lhs, ast.NamedValueExpression) and hasattr(lhs, "value"):
                    lhs = lhs.value
                if isinstance(lhs, ast.NamedValueExpression):
                    sym = lhs.symbol
                    canon = sym.type.canonicalType
                    if canon.isEnum and sym.name not in seen:
                        seen.add(sym.name)
                        self.fsms.append(Fsm(
                            instance=inst.hierarchicalPath,
                            variable=sym.name,
                            enum_type=str(sym.type).split("}")[-1] if "}" in str(sym.type) else str(sym.type),
                            states=[v.name for v in canon if isinstance(v, ast.EnumValueSymbol)],
                        ))
            return True

        pb.visit(visit)

    def _collect_types(self) -> dict[str, TypeInfo]:
        types: dict[str, TypeInfo] = {}
        for pkg in self._comp.getPackages():
            if pkg.name == "std":
                continue
            for member in pkg:
                if not isinstance(member, ast.TypeAliasType):
                    continue
                canon = member.canonicalType
                name = f"{pkg.name}::{member.name}"
                if canon.isEnum:
                    vals = {v.name: _const_int(v.value)
                            for v in canon if isinstance(v, ast.EnumValueSymbol)}
                    types[name] = TypeInfo(name, "enum", canon.bitWidth, values=vals)
                elif canon.isStruct:
                    flds = [(f.name, f.type.bitWidth) for f in canon if isinstance(f, ast.FieldSymbol)]
                    types[name] = TypeInfo(name, "struct", canon.bitWidth, fields=flds)
                else:
                    types[name] = TypeInfo(name, "alias", canon.bitWidth)
        return types


# ----------------------------------------------------------------- helpers
def _instance(sym) -> Instance:
    body = sym.body
    kind = "interface" if "Interface" in str(sym.definition.definitionKind) else "module"
    params = {p.name: _fmt_const(p.value) for p in body.parameters
              if isinstance(p, ast.ParameterSymbol) and not p.isLocalParam}
    ports = []
    for p in body.portList:
        if isinstance(p, ast.PortSymbol):
            t = p.type
            width = t.bitWidth or (t.bitstreamWidth if t.isBitstreamType else 0)  # unpacked arrays
            ports.append(Port(p.name, str(p.direction).split(".")[-1].lower(), str(t), width))
        else:  # interface port
            ports.append(Port(p.name, "interface", type(p).__name__, 0))
    return Instance(sym.hierarchicalPath, sym.definition.name, kind, params, ports)


def _parent_instance(path: str, instance_paths: set[str]) -> str | None:
    """Longest proper prefix of ``path`` (split on '.') that is an instance."""
    parts = path.split(".")
    for n in range(len(parts) - 1, 0, -1):
        cand = ".".join(parts[:n])
        if cand in instance_paths:
            return cand
    return None


def _fmt_const(value) -> str:
    try:
        return str(_const_int(value))
    except ValueError:
        return str(value)


def _severity(engine, d) -> str:
    sev = engine.getSeverity(d.code, d.location)
    return "error" if sev in (pyslang.DiagnosticSeverity.Error, pyslang.DiagnosticSeverity.Fatal) else "warning"


def _diag_code(code) -> str:
    m = re.match(r"DiagCode\((\w+)\)", str(code))
    return m.group(1) if m else str(code)


def _const_int(value) -> int:
    """Convert a slang constant such as 3'd5 or 8'hff to int."""
    text = str(value)
    m = re.fullmatch(r"(?:\d+)?'s?([dhbo])([0-9a-fA-F_]+)", text)
    if not m:
        return int(text)
    return int(m.group(2).replace("_", ""), {"d": 10, "h": 16, "b": 2, "o": 8}[m.group(1)])


def _natural_key(path: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", path)]


def parse_filelist(path: str | Path, root: str | Path | None = None):
    """Return (files, include_dirs, defines) from a .f file."""
    path = Path(path)
    root = Path(root) if root else Path.cwd()
    files: list[Path] = []
    incdirs: list[Path] = []
    defines: dict[str, object] = {}
    for raw in path.read_text().splitlines():
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if line.startswith("+incdir+"):
            incdirs += [root / d for d in line[len("+incdir+"):].split("+") if d]
        elif line.startswith("+define+"):
            for d in line[len("+define+"):].split("+"):
                if d:
                    k, _, v = d.partition("=")
                    defines[k] = v or 1
        elif line.startswith("-f "):
            f, i, d = parse_filelist(root / line[3:].strip(), root)
            files += f
            incdirs += i
            defines.update(d)
        else:
            files.append(root / line)
    return files, incdirs, defines


# --------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Elaborate SystemVerilog and report its structure.")
    ap.add_argument("sources", nargs="+", help=".f file list or source files")
    ap.add_argument("-I", "--incdir", action="append", default=[])
    ap.add_argument("-D", "--define", action="append", default=[])
    ap.add_argument("--top")
    ap.add_argument("-G", "--param", action="append", default=[], help="NAME=VALUE top parameter override")
    ap.add_argument("--tree", action="store_true", help="instance hierarchy with parameters")
    ap.add_argument("--types", action="store_true", help="package typedefs")
    ap.add_argument("--fsm", action="store_true", help="enum-typed state registers")
    ap.add_argument("--asserts", action="store_true", help="concurrent assertions")
    ap.add_argument("--all", action="store_true")
    a = ap.parse_args(argv)

    defines = dict(d.partition("=")[::2] for d in a.define)
    params = dict(p.partition("=")[::2] for p in a.param)
    if len(a.sources) == 1 and a.sources[0].endswith(".f"):
        db = DesignDB.from_filelist(a.sources[0], defines=defines, top=a.top, params=params)
    else:
        db = DesignDB.from_files(a.sources, a.incdir, defines, a.top, params)

    for d in db.diagnostics:
        print(d, file=sys.stderr)
    print(f"tops: {', '.join(db.tops)} | {len(db.instances)} instances | "
          f"{db.errors} error(s), {db.warnings} warning(s)")

    if a.tree or a.all:
        print("\n== hierarchy\n" + db.hierarchy())
    if a.types or a.all:
        print("\n== types")
        for t in db.types.values():
            detail = (", ".join(f"{n}:{w}" for n, w in t.fields) if t.kind == "struct" else
                      ", ".join(f"{n}={v}" for n, v in t.values.items()) if t.kind == "enum" else "")
            print(f"  {t.name:<26} {t.kind:<6} {t.width:>4} bits  {detail}")
    if a.fsm or a.all:
        print("\n== FSMs")
        for f in db.fsms:
            print(f"  {f.instance}.{f.variable}: {' -> '.join(f.states)}")
    if a.asserts or a.all:
        print(f"\n== assertions ({len(db.assertions)})")
        for s in db.assertions:
            print(f"  {s.instance}: {s.label}")
    return 1 if db.errors else 0


if __name__ == "__main__":
    sys.exit(main())
