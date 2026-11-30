# Project 109: AI-Powered Website Accessibility Auditor

A web accessibility auditor that inspects local HTML files or authorized public URLs for structural accessibility issues (missing `alt` text, unlabeled form controls, skipped heading levels, missing landmarks, vague links) with strict SSRF protection.

---

## Semantic HTML, Accessibility Standards & Automated Testing

1. **Semantic HTML**: Elements like `<main>`, `<nav>`, `<h1>`–`<h6>`, `<label for="...">`, and `<button>` encode structural meaning directly in the DOM so assistive technologies (screen readers, Braille displays, keyboard navigation) can announce roles and jump between regions.
2. **WCAG 2.1 Standards**: Rules map directly to Web Content Accessibility Guidelines (WCAG) criteria such as **1.1.1 Non-text Content**, **1.3.1 Info & Relationships**, **2.4.4 Link Purpose**, **3.1.1 Language of Page**, and **4.1.2 Name, Role, Value**.
3. **SSRF & Target Authorization**: Public URL scanning enforces `http`/`https`, blocks `localhost`, `.local`/`.internal`, loopback (`127.0.0.0/8`, `::1`), private (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), and cloud-metadata link-local (`169.254.0.0/16`) addresses both before and after DNS resolution.

---

## Compliance & Coverage Limitations
> **Important:** Automated checks typically catch ~30–40% of real-world accessibility barriers. Passing automated checks does **NOT** guarantee full accessibility, screen-reader usability, or legal compliance (ADA, Section 508, EN 301 549). Always combine automated audits with keyboard-only walkthroughs and manual assistive-technology testing.

---

## Running the Project
```bash
cd 109-website-accessibility-auditor
python3 main.py --file path/to/page.html
uvicorn api:app --reload
streamlit run app.py
python3 -m unittest discover -s . -p "test_*.py" -v
```
