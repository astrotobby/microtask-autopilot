# OpenTrain — Software Engineer for AI Annotation voice interview prep
Date: 14 December 2026
Candidate: Tobias Chanzera
Role: Software Engineer for AI Annotation
Listing rate: USD 55–110/hour

This is a preparation guide, not a script to impersonate the applicant. Speak in your own voice, use the real examples, and correct any detail that does not match what you actually did.

## 45-second introduction
"I'm Tobias Chanzera, based in Kenya. I have a Bachelor of Business Information Technology and I build software and automation projects using Python, JavaScript/TypeScript and Node.js. My project work includes API-backed applications, SQLite data workflows, scheduled automation, testing and quality checks. I use AI coding tools during development, but I verify the results against requirements and tests. I'm interested in this role because it combines software engineering, problem-solving and evaluating whether AI-generated code and explanations are actually correct."

## Q1 — Tell us about your software development experience
Key points:
- Strongest demonstrable languages: Python, JavaScript/TypeScript, Node.js.
- Project-based development: local HTTP APIs, database-backed workflows, task orchestration, scheduled jobs, validation, reporting.
- Comfortable reading unfamiliar code, tracing data flow and troubleshooting.
- Avoid claiming paid AI-annotation employment or Java/Rust/C++ expertise.

Example answer:
"My experience is mainly hands-on project development. I use Python for backend automation and data processing, and JavaScript/TypeScript with Node.js for web and integration work. I have built applications with a local API, SQLite persistence, scheduled jobs, structured state transitions and automated tests. I can explain the code I have written, show the repositories, and demonstrate how I debug and verify changes."

## Q2 — Describe a complex project you built
Use Microtask Autopilot as the example.
- Python application with a local HTTP API and SQLite-backed state.
- Multiple modules for opportunity intake, eligibility, scheduling, task lifecycle, execution orchestration and QA.
- Evidence-backed stages, deduplication and explicit separation of discovered, accepted, submitted, approved and paid records.
- Automated tests for the state machine, failure recovery, platform rules and data validation.
- Be clear this is an independent project, not a commercial employer deployment.

Example answer:
"One substantial project is Microtask Autopilot, a multi-module Python application. It has an HTTP API and SQLite database, a scheduler, data intake and validation, eligibility rules, task lifecycle controls and an execution/QA pipeline. I designed it so that discovering a listing is not confused with accepting work, submitting proof or receiving payment. I test the transitions and edge cases so the dashboard reports the actual state rather than an assumption."

## Q3 — How would you evaluate AI-generated code?
Answer in a repeatable sequence:
1. Restate the task and acceptance criteria.
2. Check that the output addresses the requirements, not just the happy path.
3. Review correctness, input validation, error handling, edge cases, security and maintainability.
4. Run the relevant tests; add a small reproduction test when a defect is found.
5. Report the exact observed problem, its impact and a concrete correction.

Example answer:
"I start by turning the instructions into acceptance criteria. I read the proposed code and trace the inputs, outputs and failure paths. I check edge cases, data validation, error handling and whether the change creates a security or regression risk. Then I run the relevant tests. My feedback identifies the exact requirement that failed, a reproducible example and what would make the output correct."

## Q4 — How do you identify hallucinations or incorrect reasoning?
- Separate statements directly supported by the prompt/source from assumptions.
- Verify code behavior by reading or running it.
- Use small counterexamples and boundary cases.
- Check that a citation or claimed API actually supports the statement.
- Say "not enough information" rather than inventing certainty.

Example answer:
"I compare each important claim with the available evidence. For code, I inspect or execute the relevant path instead of trusting the explanation. For factual claims, I check whether the source really supports the statement. I try counterexamples and boundary cases, and I flag uncertainty explicitly rather than filling gaps with a guess."

## Q5 — What languages and tools can you work with?
Say:
- Python
- JavaScript and TypeScript
- Node.js
- SQLite/SQL
- REST APIs, webhooks and PowerShell
- Git/GitHub, VS Code, Codex, Cursor and AI assistants

Do not claim professional proficiency in Java, Rust or C++ unless you can genuinely demonstrate it.

## Q6 — Have you worked in AI annotation before?
Truthful answer:
"I have not held a paid AI-annotation role yet. My relevant experience comes from evaluating AI-assisted development and content outputs in my own projects: checking instruction-following, correctness, relevance, clarity, edge cases and whether a result passes its tests. I understand that this role will have its own rubric, and I am comfortable following it consistently and escalating ambiguous cases."

## Q7 — How do you work with detailed rubrics and repetitive review?
- Read the rubric first and turn it into a checklist.
- Apply the same criteria consistently.
- Record evidence for borderline cases.
- Re-check a sample to detect drift.
- Escalate ambiguity rather than guess.

## Q8 — Availability and communication
" I'm based in Kenya (East Africa Time, UTC+3), available to start immediately, and can commit up to around six hours per day depending on the agreed schedule. I work remotely, keep progress documented and communicate blockers early."

## If asked for your rate
The listing advertises USD 55–110/hour. A draft opening ask is **USD 65/hour**, subject to the actual scope, acceptance criteria and whether the engagement is hourly or task-based. Do not submit the rate until you have reviewed the role's actual payment model.

## Closing question for the interviewer
"How are tasks assigned and reviewed, what quality rubric is used, and are there any language-specific or repository-specific requirements I should prepare for?"

## Truthfulness checklist before answering
- Do not say you have paid professional annotation experience.
- Do not claim Java, Rust or C++ as established skills.
- Do not claim work on a large company's production codebase.
- Do not claim you have used an employer's internal dataset.
- Describe Microtask Autopilot and other repositories as independent projects.
- For every example, be ready to explain what you personally built, what tools you used, and how you tested it.
