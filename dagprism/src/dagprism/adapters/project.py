"""Demand-driven project module loading. Python's import machinery is never invoked."""

import ast
from dataclasses import replace

from ..core.model import AnalysisLimits, Location
from .dependencies import LimitExceeded
from .providers import SourceError, SourceProvider
from .python_helpers import Frames
from .python_symbols import Coordinates, Problem, Reference, Scope, Symbol, discover


def bounded_tree(source: str, limits: AnalysisLimits) -> tuple[ast.Module, int]:
    if (
        len(source) > limits.max_source_bytes
        or len(source.encode()) > limits.max_source_bytes
    ):
        raise LimitExceeded
    tree = ast.parse(source)
    stack: list[tuple[ast.AST, int]] = [(tree, 1)]
    count = 0
    while stack:
        node, depth = stack.pop()
        count += 1
        if depth > limits.max_ast_depth or count > limits.max_ast_nodes:
            raise LimitExceeded
        stack.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    return tree, count


class Project:
    def __init__(
        self, provider: SourceProvider, framework: str, limits: AnalysisLimits
    ):
        self.provider = provider
        self.framework = framework
        self.limits = limits
        self.frames = Frames(limits)
        self.remaining = limits.max_total_source_bytes
        self.nodes = limits.max_ast_nodes
        self.loaded = 0
        self.modified: set[tuple[str, str | None]] = set()
        self.scopes: dict[str, Scope] = {}
        self.missing: dict[str, str] = {}
        self.active: set[tuple[str, str | None]] = set()
        self.loading: set[str] = set()
        self.wildcards: list[Location] = []

    def check_framework(self) -> None:
        # A local module with the framework name makes decorator identity unsafe.
        for path in (self.framework + ".py", self.framework + "/__init__.py"):
            try:
                if self.provider.read_source(path, 0) is None:
                    continue
            except SourceError as exc:
                if exc.code != "ANALYSIS_LIMIT_EXCEEDED":
                    raise
            raise SourceError("SHADOWED_FRAMEWORK")

    def load(self, path: str, depth: int) -> tuple[dict[str, Symbol], str | None]:
        if depth > self.limits.max_import_depth:
            raise LimitExceeded
        if path in self.loading:
            raise SourceError("CIRCULAR_IMPORT")
        if path in self.missing:
            raise SourceError(self.missing[path])
        if path in self.scopes:
            return {}, None
        self.loading.add(path)
        try:
            source = self.provider.read_source(
                path, min(self.remaining, self.limits.max_source_bytes)
            )
            if source is None:
                raise SourceError("UNRESOLVED_IMPORT")
            self.remaining -= len(source.encode())
            self.loaded += 1
            if self.loaded > self.limits.max_modules:
                raise LimitExceeded
            scope = Scope(self.framework, Coordinates(source, path), self, depth)
            try:
                tree, count = bounded_tree(
                    source, replace(self.limits, max_ast_nodes=self.nodes)
                )
                self.nodes -= count
                self.frames.register(source, tree, scope)
            except (SyntaxError, ValueError, OverflowError) as exc:
                raise SourceError("SYNTAX_ERROR") from exc
            result = discover(tree, scope)
            self.scopes[path] = scope
            return result
        except SourceError as exc:
            if exc.code == "ANALYSIS_LIMIT_EXCEEDED":
                raise LimitExceeded from exc
            self.missing[path] = exc.code
            raise
        finally:
            self.loading.remove(path)

    def reference(
        self, scope: Scope, stmt: ast.Import | ast.ImportFrom, alias: ast.alias
    ) -> Symbol:
        site = scope.loc(stmt)
        depth = scope.depth + 1
        if isinstance(stmt, ast.Import):
            name = alias.name if alias.asname else alias.name.split(".")[0]
            return Reference(
                "import",
                path=name.replace(".", "/"),
                member=None,
                dotted=(alias.name.replace(".", "/"),) if not alias.asname else (),
                depth=depth,
                site=site,
            )
        parts = (stmt.module or "").split(".") if stmt.module else []
        if stmt.level:
            base = (site.file or "").split("/")[:-1]
            if stmt.level > len(base):
                return Problem("problem", code="UNSAFE_SOURCE_PATH", site=site)
            parts = base[: len(base) + 1 - stmt.level] + parts
            # Inside a package initializer, "from . import child" binds the
            # submodule directly. Looking up the same export would recurse.
            if (
                stmt.level == 1
                and not stmt.module
                and (site.file or "").endswith("/__init__.py")
            ):
                return Reference(
                    "import",
                    path="/".join([*parts, alias.name]),
                    member=None,
                    depth=depth,
                    site=site,
                )
        return Reference(
            "import", path="/".join(parts), member=alias.name, depth=depth, site=site
        )

    def module(self, path: str, depth: int) -> Scope:
        parts = path.split("/")
        if len(parts) > self.limits.max_import_depth:
            raise LimitExceeded
        for i in range(1, len(parts)):
            self.load("/".join(parts[:i]) + "/__init__.py", depth)
        file = path + "/__init__.py"
        try:
            self.load(file, depth)
        except SourceError as exc:
            if exc.code != "UNRESOLVED_IMPORT":
                raise
            file = path + ".py"
            self.load(file, depth)
        return self.scopes[file]

    def attribute(self, ref: Reference, name: str) -> Symbol:
        path = ref.path + "/" + name
        imported = any(p == path or p.startswith(path + "/") for p in ref.dotted)
        return self.resolve(replace(ref, member=name, allow_submodule=imported))

    def resolve(self, ref: Reference) -> Symbol:
        key = (ref.path, ref.member)
        if key in self.modified:
            return Problem("problem", code="UNRESOLVED_IMPORT", site=ref.site)
        if key in self.active:
            return Problem("problem", code="CIRCULAR_IMPORT", site=ref.site)
        self.active.add(key)
        try:
            if len(self.active) > self.limits.max_import_depth:
                raise LimitExceeded
            scope = self.module(ref.path, ref.depth)
            if ref.member is None:
                return ref
            symbol = scope.names.get(ref.member)
            if isinstance(symbol, Reference):
                return self.resolve(replace(symbol, depth=ref.depth + 1))
            if symbol is not None and symbol.role not in {
                "range_builtin",
                "print_builtin",
            }:
                return symbol
            if ref.allow_submodule and (scope.loc.file or "").endswith("/__init__.py"):
                sub = replace(ref, path=ref.path + "/" + ref.member, member=None)
                self.module(sub.path, sub.depth)
                return sub
            raise SourceError("UNRESOLVED_IMPORT")
        except SourceError as exc:
            return Problem("problem", code=exc.code, site=ref.site)
        finally:
            self.active.remove(key)
