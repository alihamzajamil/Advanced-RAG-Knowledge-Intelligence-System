# ruff: noqa: E501 - the corpus is prose, kept one paragraph per line.
"""Build the evaluation corpus: five documents about a fictional company, Halvard Robotics.

Everything here is invented for evaluation (no real company, person or product). The text is
the single source of truth; the script writes it as PDF, DOCX, Markdown and plain text so the
evaluation exercises every extraction path. Output is deterministic.

    cd backend && uv run python ../scripts/build_eval_corpus.py
"""

from __future__ import annotations

import html
from pathlib import Path

import docx
import pymupdf

OUT = Path(__file__).resolve().parents[1] / "evaluation" / "corpus" / "halvard"

# --- Employee handbook (PDF, one list entry per page) ----------------------------------------

HANDBOOK_PAGES: list[list[tuple[str, str]]] = [
    [
        ("h1", "Halvard Robotics Employee Handbook"),
        (
            "p",
            "This handbook applies to all permanent employees of Halvard Robotics from 1 January 2025. It replaces the 2023 edition. Contractors are covered by their individual agreements, not by this handbook.",
        ),
        ("h2", "Working Hours"),
        (
            "p",
            "The standard working week is 37.5 hours, normally Monday to Friday. Core hours are 10:00 to 15:00, when everyone is expected to be available. Outside core hours, employees choose their own start and finish times in agreement with their manager.",
        ),
        (
            "p",
            "Overtime must be approved in advance by a manager. Approved overtime is compensated with time off in lieu at a rate of 1.5 hours for every hour worked.",
        ),
        ("h2", "Remote Work"),
        (
            "p",
            "Employees may work remotely up to three days per week. Teams agree on at least one shared office day each week. Working from another country requires written approval from People Operations and is limited to 20 working days per calendar year.",
        ),
    ],
    [
        ("h2", "Annual Leave"),
        (
            "p",
            "Each employee is entitled to 27 days of paid annual leave per year, in addition to public holidays. Part-time employees receive a pro-rated entitlement.",
        ),
        (
            "p",
            "Up to five unused days may be carried over into the next year. Carried-over days must be taken by 31 March, after which they expire.",
        ),
        (
            "p",
            "Leave requests of more than ten consecutive working days must be submitted at least six weeks in advance.",
        ),
        ("h2", "Sick Leave"),
        (
            "p",
            "Employees who are ill must inform their manager before 09:30 on the first day of absence. A medical certificate is required for absences longer than five consecutive working days. Sick leave is paid at full salary for up to 60 days in any rolling twelve-month period.",
        ),
        ("h2", "Parental Leave"),
        (
            "p",
            "Primary caregivers receive 26 weeks of paid parental leave and secondary caregivers receive 8 weeks. Parental leave can be taken in up to three separate blocks within two years of the birth or adoption.",
        ),
    ],
    [
        ("h2", "Expenses"),
        (
            "p",
            "Business expenses are reimbursed when submitted through the Ledgerline expense tool within 30 days of purchase, together with an itemised receipt. Claims above 500 euros require approval from a department head before purchase.",
        ),
        (
            "p",
            "Meals during business travel are reimbursed up to 45 euros per day. Alcohol is never reimbursed.",
        ),
        ("h2", "Business Travel"),
        (
            "p",
            "All flights and hotels are booked through the Halvard travel desk. Economy class is standard for flights shorter than six hours; premium economy is allowed for longer flights. Hotel costs are reimbursed up to 160 euros per night, or 220 euros per night in London, Paris and Zurich.",
        ),
        ("p", "Train travel is preferred over flying for journeys under four hours."),
    ],
    [
        ("h2", "Equipment"),
        (
            "p",
            "New employees receive a laptop and a monitor on their first day. Laptops are replaced every four years, or earlier if repair is not economical. Employees may claim up to 300 euros once every three years for home office furniture.",
        ),
        ("h2", "Learning and Development"),
        (
            "p",
            "Every employee has an annual learning budget of 1,200 euros for courses, conferences and books. Unused budget does not carry over. Employees may also spend up to five working days per year on approved training.",
        ),
        ("h2", "Code of Conduct"),
        (
            "p",
            "Gifts from suppliers worth more than 50 euros must be declared to the compliance team and may not be accepted. Concerns about misconduct can be reported anonymously through the SpeakUp line, which is run by an independent provider.",
        ),
    ],
]

# --- Annual report (DOCX, with tables) -------------------------------------------------------

REPORT: list[tuple[str, object]] = [
    ("title", "Halvard Robotics Annual Report 2025"),
    ("h1", "Executive Summary"),
    (
        "p",
        "Halvard Robotics had its strongest year to date. Revenue grew 22 percent to 148.6 million euros, driven by demand for the Kestrel collaborative arm in logistics. Operating margin improved from 9.1 percent to 11.4 percent.",
    ),
    ("p", "The company shipped 4,310 robotic arms during the year, compared with 3,350 in 2024."),
    ("h1", "Revenue by Region"),
    (
        "p",
        "Europe remained the largest market. The fastest growth came from North America, where revenue rose 41 percent after the opening of the Toronto service hub in April.",
    ),
    (
        "table",
        [
            ["Region", "Revenue 2025 (million euros)", "Share of total"],
            ["Europe", "81.7", "55%"],
            ["North America", "40.1", "27%"],
            ["Asia-Pacific", "26.8", "18%"],
        ],
    ),
    ("h1", "Products"),
    (
        "p",
        "The Kestrel arm accounted for 63 percent of units shipped. The older Heron arm was discontinued in September 2025; spare parts for the Heron will remain available until 2030.",
    ),
    ("p", "Research and development spending was 17.9 million euros, or 12 percent of revenue."),
    ("h1", "People"),
    ("p", "Headcount grew to 612 employees at year end. Employee turnover fell to 8.3 percent."),
    (
        "table",
        [
            ["Function", "2024", "2025"],
            ["Engineering", "198", "251"],
            ["Manufacturing", "176", "204"],
            ["Sales and Service", "97", "118"],
            ["Administration", "34", "39"],
        ],
    ),
    ("h1", "Risks and Outlook"),
    (
        "p",
        "The main risks are dependence on a single supplier for precision gearboxes, rising semiconductor prices and slower growth in European logistics. To reduce supplier risk, a second gearbox supplier will be qualified in 2026.",
    ),
    (
        "p",
        "For 2026 the company expects revenue growth of 15 to 18 percent and plans to open a production line in Brno.",
    ),
]

# --- Product manual (Markdown) ---------------------------------------------------------------

MANUAL = """# Kestrel Collaborative Arm: Operator Manual

## Specifications

The Kestrel is a six-axis collaborative robot arm. It has a maximum payload of 12 kg and a reach of 1,300 mm. Repeatability is plus or minus 0.03 mm. The arm weighs 33 kg and runs on 100 to 240 volt mains power.

The arm is rated IP54, which protects it against dust and splashing water. The permitted operating temperature is 0 to 45 degrees Celsius.

## Installation

Mount the arm on a surface that can withstand a tipping torque of at least 1,500 Nm. Leave a clearance of 500 mm around the base for cable routing. The controller cabinet must stand within 5 metres of the arm, the length of the supplied cable.

## Safety

The arm stops automatically when contact force exceeds 150 newtons. Safety zones are configured in the Perch software. In reduced-speed mode the tool speed is limited to 250 mm per second, which is required whenever a person is inside the collaborative zone.

The emergency stop button on the teach pendant cuts power to all joints. After an emergency stop, the arm can only be restarted from the teach pendant, never remotely.

## Maintenance

Inspect the joint seals every 500 operating hours. Replace the gearbox lubricant every 8,000 operating hours or every two years, whichever comes first. Recalibrate the arm after any collision or after it has been moved to a new mounting surface.

## Error Codes

E-104 means a joint temperature above 80 degrees Celsius. Let the arm cool down for 30 minutes before restarting.

E-217 means communication with the controller was lost. Check the controller cable and restart the controller.

E-305 means the payload is above the configured limit. Reduce the payload or update the payload setting in Perch.

E-412 means an encoder fault in one of the joints. Do not restart the arm; contact Halvard service.

## Warranty

The Kestrel has a warranty of 36 months from delivery, covering parts and labour. The warranty is void if the arm is opened by anyone other than a certified Halvard technician.
"""

# --- IT security policy (plain text) ---------------------------------------------------------

SECURITY = """HALVARD ROBOTICS IT SECURITY POLICY

PASSWORDS
Passwords must be at least 14 characters long. Passwords are changed only when there is a sign of compromise; there is no scheduled rotation. A password manager approved by IT must be used to store work passwords.

MULTI-FACTOR AUTHENTICATION
Multi-factor authentication is mandatory for email, the VPN and all production systems. Hardware security keys are issued to administrators and to employees in finance.

DEVICES
Work laptops use full-disk encryption and lock automatically after five minutes of inactivity. Personal devices may be used for email and chat only, and only after installing the Halvard device management profile.

DATA CLASSIFICATION
Data is classified as Public, Internal, Confidential or Restricted. Customer robot telemetry is Confidential. Source code for the Perch software is Restricted and may not be stored outside the company code repository.

INCIDENT REPORTING
Suspected security incidents must be reported to the security team within one hour, by email to the security desk or by calling the internal number 4400. Phishing emails should be reported with the Report Phishing button and then deleted.

ACCESS REVIEWS
Managers review the access rights of their team every quarter. Accounts of employees who leave the company are disabled on their last working day.
"""

# --- Onboarding FAQ (Markdown) ---------------------------------------------------------------

FAQ = """# New Starter FAQ

## When do I get paid?

Salaries are paid on the 25th of each month. If the 25th falls on a weekend, payment is made on the last working day before it.

## Who do I contact about my contract?

Questions about contracts, salary and benefits go to People Operations. Technical problems go to the IT help desk.

## Is there a pension plan?

Yes. Halvard contributes 6 percent of base salary to the company pension plan, and matches employee contributions up to an additional 3 percent.

## Do I get a mentor?

Every new starter is paired with an onboarding buddy from another team for their first three months.

## How long is the probation period?

The probation period is six months. Notice during probation is two weeks for both sides.
"""


def build_pdf(path: Path) -> None:
    css = "h1 {font-size: 20px; font-weight: bold;} h2 {font-size: 15px; font-weight: bold;} p {font-size: 11px;}"
    writer = pymupdf.DocumentWriter(str(path))
    rect = pymupdf.paper_rect("a4")
    where = pymupdf.Rect(rect.x0 + 56, rect.y0 + 56, rect.x1 - 56, rect.y1 - 56)
    for page in HANDBOOK_PAGES:
        body = "".join(f"<{tag}>{html.escape(text)}</{tag}>" for tag, text in page)
        story = pymupdf.Story(html=body, user_css=css)
        device = writer.begin_page(rect)
        more, _ = story.place(where)
        if more:
            raise SystemExit("handbook page overflows: shorten it")
        story.draw(device)
        writer.end_page()
    writer.close()
    with pymupdf.open(path) as doc:  # fixed metadata: reproducible output
        doc.set_metadata(
            {
                "title": "Halvard Robotics Employee Handbook",
                "producer": "",
                "creator": "",
                "creationDate": "",
                "modDate": "",
            }
        )
        doc.saveIncr()


def build_docx(path: Path) -> None:
    document = docx.Document()
    for kind, content in REPORT:
        if kind == "title":
            document.add_heading(str(content), level=0)
            document.core_properties.title = str(content)
        elif kind == "h1":
            document.add_heading(str(content), level=1)
        elif kind == "p":
            document.add_paragraph(str(content))
        elif kind == "table":
            rows = content
            if not isinstance(rows, list):
                raise TypeError("a table needs a list of rows")
            table = document.add_table(rows=len(rows), cols=len(rows[0]))
            for r, row in enumerate(rows):
                for c, cell in enumerate(row):
                    table.cell(r, c).text = cell
    document.save(str(path))


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    build_pdf(OUT / "employee_handbook.pdf")
    build_docx(OUT / "annual_report_2025.docx")
    (OUT / "kestrel_manual.md").write_text(MANUAL)
    (OUT / "it_security_policy.txt").write_text(SECURITY)
    (OUT / "new_starter_faq.md").write_text(FAQ)
    for file in sorted(OUT.iterdir()):
        print(f"{file.name:28} {file.stat().st_size:>7} bytes")


if __name__ == "__main__":
    main()
