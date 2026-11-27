<div align="center">
 WCAG 2.1 AI Accessibility Scanner
</div>
📖 Overview

Manually checking a website against WCAG 2.1 is slow and needs specialised knowledge. This tool automates the process:

🔎 It crawls your website and discovers its pages.

🧪 It audits every page with the axe-core accessibility engine.

🤖 It asks a local AI model (Llama 3.2) to explain each issue and suggest a code fix.

📊 It shows everything in a live dashboard with a separate report for every page.

🔒 Everything runs on your own machine. No cloud AI service and no API key needed.

<!-- 📸 Add a screenshot of the dashboard here: ![Dashboard](docs/screenshot.png) -->

	Feature	Description

🕸️	Automatic page discovery	Enter one URL and the tool finds internal pages (same domain, up to 10 by default), including links in navbars, menus, headers, sidebars and footers.

♿	WCAG 2.1 auditing	Runs axe-core on every page inside a real headless Chromium browser.

🤖	AI explanations	For each violation, Llama 3.2 gives a plain-English explanation, who is affected, and a before/after code fix.

📄	Page-wise reports	Every page gets its own collapsible row with severity badges and violation cards.

⏱️	Live progress	Progress bar, page counter and estimated time remaining, streamed with Server-Sent Events.

🎯	Severity summary	Overall totals for 🔴 Critical, 🟠 Serious, 🔵 Moderate and 🟢 Minor issues.

🔐	Login support	Optional per-site login configuration. Pages that redirect to a login screen are flagged as "Login required".


🧰 Tech Stack

Layer	Technology

🐍 Backend	Python, Flask

🎭 Browser automation	Playwright (Chromium)

♿ Accessibility engine	axe-core via axe-playwright-python

🧠 AI model	Llama 3.2 served locally by Ollama

🎨 Frontend	HTML, CSS, JavaScript (EventSource / SSE)
