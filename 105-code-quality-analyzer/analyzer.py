"""
Static AST-based Python Code Quality Analyzer.
Never executes analyzed source code; separates deterministic static findings
from advisory refactoring suggestions.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, asdict
from typing import Any, Dict, List, Set, Tuple

SAFETY_DISCLAIMER = (
    "Disclaimer: Static analysis identifies structural smells, style violations, and "
    "complexity hotspots without executing code. Passing this analyzer does NOT "
    "guarantee code security, runtime correctness, or absence of logic bugs."
)


@dataclass
class Finding:
    rule_id: str
    category: str
    severity: str  # "error", "warning", "info"
    line: int
    message: str


@dataclass
class FunctionMetric:
    name: str
    start_line: int
    end_line: int
    line_count: int
    arg_count: int
    cyclomatic_complexity: int
    max_nesting_depth: int
    has_docstring: bool


@dataclass
class Suggestion:
    related_rule: str
    title: str
    explanation: str
    recommended_action: str


def compute_cyclomatic_complexity(func_node: ast.AST) -> int:
    """
    Compute McCabe cyclomatic complexity for a function/method AST node.
    Starts at 1 and increments for each decision branch.
    """
    complexity = 1
    for node in ast.walk(func_node):
        if isinstance(node, (ast.If, ast.While, ast.For, ast.AsyncFor, ast.ExceptHandler, ast.IfExp)):
            complexity += 1
        elif isinstance(node, ast.BoolOp):
            complexity += max(0, len(node.values) - 1)
        elif isinstance(node, ast.comprehension):
            complexity += len(node.ifs)
    return complexity


def compute_max_nesting(node: ast.AST, current_depth: int = 0) -> int:
    """Measure deepest control-flow block nesting inside a function."""
    branch_types = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
    max_d = current_depth
    for child in ast.iter_child_nodes(node):
        next_depth = current_depth + 1 if isinstance(child, branch_types) else current_depth
        max_d = max(max_d, compute_max_nesting(child, next_depth))
    return max_d


def _collect_referenced_names(tree: ast.AST) -> Set[str]:
    """Collect root identifiers referenced anywhere outside import statements."""
    refs: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Load, ast.Del)):
            refs.add(node.id)
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            refs.add(node.value.id)
    return refs


def analyze_source(
    source_code: str,
    filename: str = "<uploaded.py>",
    max_line_length: int = 100,
    max_function_lines: int = 40,
    max_complexity: int = 10,
) -> Dict[str, Any]:
    """
    Perform purely static analysis on Python source code (zero code execution).
    Returns a structured report separating `deterministic_findings` from `ai_suggestions`.
    """
    if source_code is None or not source_code.strip():
        raise ValueError("Source code cannot be empty.")

    lines = source_code.splitlines()
    findings: List[Finding] = []
    function_metrics: List[FunctionMetric] = []

    # 1. Line-level deterministic style checks
    for idx, line in enumerate(lines, start=1):
        if len(line) > max_line_length:
            findings.append(
                Finding(
                    rule_id="STY001",
                    category="style",
                    severity="info",
                    line=idx,
                    message=f"Line exceeds {max_line_length} characters ({len(line)} chars).",
                )
            )
        if line.rstrip() != line:
            findings.append(
                Finding(
                    rule_id="STY002",
                    category="style",
                    severity="info",
                    line=idx,
                    message="Trailing whitespace detected.",
                )
            )
        if "\t" in line[: len(line) - len(line.lstrip())]:
            findings.append(
                Finding(
                    rule_id="STY003",
                    category="style",
                    severity="warning",
                    line=idx,
                    message="Tab indentation detected; PEP 8 recommends 4 spaces.",
                )
            )

    # 2. AST structural, complexity, import, and quality checks
    try:
        tree = ast.parse(source_code, filename=filename)
    except SyntaxError as exc:
        findings.append(
            Finding(
                rule_id="SYN001",
                category="syntax",
                severity="error",
                line=exc.lineno or 1,
                message=f"SyntaxError: {exc.msg}",
            )
        )
        return {
            "filename": filename,
            "total_lines": len(lines),
            "syntax_valid": False,
            "quality_score": 0,
            "deterministic_findings": [asdict(f) for f in findings],
            "function_metrics": [],
            "ai_suggestions": [
                asdict(
                    Suggestion(
                        related_rule="SYN001",
                        title="Resolve Python syntax error first",
                        explanation="AST-based complexity and import checks require valid Python syntax.",
                        recommended_action=f"Check line {exc.lineno or 1} near '{(exc.text or '').strip()}'.",
                    )
                )
            ],
            "disclaimer": SAFETY_DISCLAIMER,
        }

    # Check module docstring
    if not ast.get_docstring(tree):
        findings.append(
            Finding(
                rule_id="DOC001",
                category="documentation",
                severity="info",
                line=1,
                message="Module is missing a top-level docstring.",
            )
        )

    referenced_names = _collect_referenced_names(tree)
    imported_symbols: List[Tuple[str, int]] = []

    for node in ast.walk(tree):
        # Unused & wildcard imports
        if isinstance(node, ast.Import):
            for alias in node.names:
                bound_name = alias.asname or alias.name.split(".")[0]
                imported_symbols.append((bound_name, node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.module == "__future__":
                continue
            for alias in node.names:
                if alias.name == "*":
                    findings.append(
                        Finding(
                            rule_id="IMP002",
                            category="imports",
                            severity="warning",
                            line=node.lineno,
                            message=f"Wildcard import 'from {node.module} import *' pollutes namespace.",
                        )
                    )
                else:
                    bound_name = alias.asname or alias.name
                    imported_symbols.append((bound_name, node.lineno))

        # Bare except
        elif isinstance(node, ast.ExceptHandler) and node.type is None:
            findings.append(
                Finding(
                    rule_id="QUA001",
                    category="reliability",
                    severity="warning",
                    line=node.lineno,
                    message="Bare 'except:' catches SystemExit and KeyboardInterrupt; catch specific exceptions.",
                )
            )

        # Dangerous dynamic execution calls (detected statically without running!)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"eval", "exec"}:
            findings.append(
                Finding(
                    rule_id="SEC001",
                    category="security_smell",
                    severity="warning",
                    line=node.lineno,
                    message=f"Call to '{node.func.id}()' detected; avoid executing dynamic strings.",
                )
            )

        # Class naming & docstring
        elif isinstance(node, ast.ClassDef):
            if not re.match(r"^[A-Z][a-zA-Z0-9]*$", node.name):
                findings.append(
                    Finding(
                        rule_id="STY004",
                        category="style",
                        severity="info",
                        line=node.lineno,
                        message=f"Class '{node.name}' should follow CapWords naming convention.",
                    )
                )
            if not ast.get_docstring(node):
                findings.append(
                    Finding(
                        rule_id="DOC002",
                        category="documentation",
                        severity="info",
                        line=node.lineno,
                        message=f"Class '{node.name}' is missing a docstring.",
                    )
                )

        # Function metrics & smells
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
            line_count = end_line - node.lineno + 1
            arg_count = len(node.args.args) + len(node.args.kwonlyargs)
            complexity = compute_cyclomatic_complexity(node)
            nesting = compute_max_nesting(node)
            has_doc = ast.get_docstring(node) is not None

            function_metrics.append(
                FunctionMetric(
                    name=node.name,
                    start_line=node.lineno,
                    end_line=end_line,
                    line_count=line_count,
                    arg_count=arg_count,
                    cyclomatic_complexity=complexity,
                    max_nesting_depth=nesting,
                    has_docstring=has_doc,
                )
            )

            if not re.match(r"^_?[a-z_][a-z0-9_]*$", node.name):
                findings.append(
                    Finding(
                        rule_id="STY005",
                        category="style",
                        severity="info",
                        line=node.lineno,
                        message=f"Function '{node.name}' should use snake_case naming.",
                    )
                )

            if not has_doc:
                findings.append(
                    Finding(
                        rule_id="DOC003",
                        category="documentation",
                        severity="info",
                        line=node.lineno,
                        message=f"Function '{node.name}' is missing a docstring.",
                    )
                )

            if line_count > max_function_lines:
                findings.append(
                    Finding(
                        rule_id="MAINT001",
                        category="maintainability",
                        severity="warning",
                        line=node.lineno,
                        message=f"Function '{node.name}' is {line_count} lines long (limit: {max_function_lines}).",
                    )
                )

            if complexity > max_complexity:
                findings.append(
                    Finding(
                        rule_id="COMP001",
                        category="complexity",
                        severity="warning",
                        line=node.lineno,
                        message=f"Function '{node.name}' has cyclomatic complexity {complexity} (limit: {max_complexity}).",
                    )
                )

            if nesting > 3:
                findings.append(
                    Finding(
                        rule_id="COMP002",
                        category="complexity",
                        severity="warning",
                        line=node.lineno,
                        message=f"Function '{node.name}' has deep nesting (depth {nesting} > 3).",
                    )
                )

            if arg_count > 6:
                findings.append(
                    Finding(
                        rule_id="MAINT002",
                        category="maintainability",
                        severity="info",
                        line=node.lineno,
                        message=f"Function '{node.name}' accepts {arg_count} parameters (> 6); consider a config dataclass.",
                    )
                )

            # Mutable default arguments
            for default in list(node.args.defaults) + [d for d in node.args.kw_defaults if d is not None]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    findings.append(
                        Finding(
                            rule_id="BUG001",
                            category="bug_risk",
                            severity="warning",
                            line=node.lineno,
                            message=f"Function '{node.name}' uses a mutable default argument (list/dict/set).",
                        )
                    )
                    break

    # Report unused imports
    for sym, lineno in imported_symbols:
        if sym not in referenced_names:
            findings.append(
                Finding(
                    rule_id="IMP001",
                    category="imports",
                    severity="warning",
                    line=lineno,
                    message=f"Unused import '{sym}'.",
                )
            )

    findings.sort(key=lambda f: (f.line, f.rule_id))

    # Maintainability score heuristic (0-100)
    penalty = sum(12 if f.severity == "error" else (5 if f.severity == "warning" else 1.5) for f in findings)
    score = max(0, min(100, round(100 - penalty)))

    suggestions = _generate_ai_suggestions(findings, function_metrics)

    return {
        "filename": filename,
        "total_lines": len(lines),
        "syntax_valid": True,
        "quality_score": score,
        "summary": {
            "total_findings": len(findings),
            "warnings_and_errors": sum(1 for f in findings if f.severity in {"warning", "error"}),
            "functions_analyzed": len(function_metrics),
            "max_cyclomatic_complexity": max((m.cyclomatic_complexity for m in function_metrics), default=0),
        },
        "deterministic_findings": [asdict(f) for f in findings],
        "function_metrics": [asdict(m) for m in function_metrics],
        "ai_suggestions": [asdict(s) for s in suggestions],
        "disclaimer": SAFETY_DISCLAIMER,
    }


def _generate_ai_suggestions(
    findings: List[Finding],
    metrics: List[FunctionMetric],
) -> List[Suggestion]:
    """
    Generate advisory improvement explanations strictly separated from deterministic findings.
    """
    rule_ids = {f.rule_id for f in findings}
    suggestions: List[Suggestion] = []

    if "IMP001" in rule_ids or "IMP002" in rule_ids:
        suggestions.append(
            Suggestion(
                related_rule="IMP001/IMP002",
                title="Clean up unused and wildcard imports",
                explanation=(
                    "Unused imports increase module startup overhead and obscure true dependencies, "
                    "while wildcard imports ('import *') hide where symbols originate."
                ),
                recommended_action="Remove unreferenced imports and replace wildcard imports with explicit symbol names.",
            )
        )

    if "COMP001" in rule_ids or "MAINT001" in rule_ids or "COMP002" in rule_ids:
        complex_funcs = [m.name for m in metrics if m.cyclomatic_complexity > 10 or m.line_count > 40]
        target_list = ", ".join(complex_funcs[:3]) or "flagged functions"
        suggestions.append(
            Suggestion(
                related_rule="COMP001/MAINT001",
                title=f"Decompose high-complexity function(s): {target_list}",
                explanation=(
                    "High cyclomatic complexity and deep nesting force readers to track many execution paths "
                    "simultaneously and require exponentially more unit test cases."
                ),
                recommended_action=(
                    "Extract cohesive sub-tasks into smaller helper functions, apply early-return guard clauses "
                    "to flatten nested 'if' blocks, and replace long if/elif chains with dispatch dictionaries."
                ),
            )
        )

    if "BUG001" in rule_ids:
        suggestions.append(
            Suggestion(
                related_rule="BUG001",
                title="Eliminate mutable default arguments",
                explanation=(
                    "In Python, default argument expressions are evaluated once at function definition time, "
                    "causing lists or dicts to retain state across unrelated calls."
                ),
                recommended_action="Default the parameter to 'None' and initialize a fresh list/dict inside the function body.",
            )
        )

    if "QUA001" in rule_ids or "SEC001" in rule_ids:
        suggestions.append(
            Suggestion(
                related_rule="QUA001/SEC001",
                title="Harden exception handling and dynamic execution paths",
                explanation=(
                    "Bare 'except:' clauses mask programming errors and interrupt signals, while 'eval()'/'exec()' "
                    "create severe injection risks if untrusted input ever reaches them."
                ),
                recommended_action="Catch specific exception types (e.g., ValueError) and use 'ast.literal_eval' or explicit parsers instead of eval/exec.",
            )
        )

    if not suggestions:
        suggestions.append(
            Suggestion(
                related_rule="GENERAL",
                title="Code structure looks clean — continue verifying with tests",
                explanation="No major structural or complexity hotspots were flagged by deterministic checks.",
                recommended_action="Maintain comprehensive unit tests, type annotations, and peer review for domain logic correctness.",
            )
        )

    return suggestions
