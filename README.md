# Console Council

Console Council is a Python-based orchestration demo built atop Google’s ADK (Agent Development Kit). It features multiple LLM-backed personas (Arbitrator, Oracle, Pragmatist, Contrarian, Empath) that collaborate to help a user work through a conflict. 

## Features
- Multi-agent flow using Google ADK 1.18.0
- Arbitrator-driven intake with structured state transitions (intake, council, questions, final)
- Tool integrations (magic eight ball, council-state getter/setter)
- Asynchronous streaming with persistent sessions per agent
- User responses captured between phases and injected into session state

## System Requirements
- Windows OS with PowerShell (recommended for sound effects)
- winsound (recommended for sound effects)
- Python 3.13 
- google-adk==1.18.0, colorama
- Internet connectivity
- A valid GOOGLE_API_KEY set in local environment variable

## Setup & Usage
1. Create/activate a virtual environment with Python 3.13.
2. Install dependencies:
   pip install google-adk==1.18.0 colorama
3. Configure GOOGLE_API_KEY environment variable
4. From the repo root, run the CLI:
   python console_council.py

Once running:
- Provide your conflict statement when prompted.
- Answer the Arbitrator’s intake questions (up to five).
- Observe the council’s deliberations and add notes when prompted.
- Review the final recommendation synthesized by the Arbitrator.
