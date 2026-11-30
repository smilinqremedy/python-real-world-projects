# Project 105: AI-Powered Software Code Quality Analyzer

A static Python code quality analyzer built on Python's Abstract Syntax Tree (`ast`) module that inspects structure, style compliance, unused imports, cyclomatic complexity, and maintainability smells **without ever executing analyzed code**.

---

## Core Concepts Explained

### 1. AST Parsing (Zero Code Execution)
Python's `ast.parse()` converts source code into an in-memory tree of syntax nodes (`Module`, `FunctionDef`, `Import`, `If`, `Call`) purely by lexing and parsing text. Because the code is never compiled or executed (`exec`/`eval`/`import`), malicious or broken scripts cannot trigger side effects during inspection.

### 2. Static Linting vs. AI Suggestions
- **Deterministic Static Findings**: Reproducible rule checks (line length, trailing whitespace, missing docstrings, unused imports, bare `except:`, mutable default arguments, `eval()`/`exec()` usage).
- **Advisory Suggestions**: Separated cleanly from deterministic facts, explaining *why* flagged patterns hurt maintainability and how to refactor them (e.g., guard clauses, dispatch tables, `None` sentinel defaults).

### 3. Cyclomatic Complexity
McCabe's cyclomatic complexity $M$ counts the number of linearly independent paths through a function:
$$M = 1 + \text{branches}$$
Each `if`, `for`, `while`, `except`, boolean operator (`and`/`or`), and ternary expression adds a branch. Lower complexity ($M \le 10$) makes functions easier to reason about and test thoroughly.

---

## Limitations & Security Disclaimer
> **Important:** Passing automated static checks does **NOT** guarantee code security, functional correctness, or absence of runtime bugs. Static analysis complements—but never replaces—unit testing, integration testing, and human code review.

---

## Running the Project
```bash
cd 105-code-quality-analyzer
python3 main.py --file analyzer.py
uvicorn api:app --reload
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
