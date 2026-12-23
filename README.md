# Pivot: personal investing assistant

A Windows desktop app that reads a moomoo brokerage account **read-only** and turns a fixed monthly deposit into a
rule-based buy list, with a plain-English reason for each line.

- Rules are backtested over 10 years on after-tax returns and compared against index funds.
- The fee model was checked against real orders.
- It never places or changes orders.

Built with Python, FastAPI, React, TypeScript, SQLite and the Claude API.

## Run it

```powershell
pip install -r requirements.txt
```

```powershell
Copy-Item .env.example .env
```

Add your own keys to `.env`, then:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

Live portfolio data needs moomoo OpenD running and signed in. `build.ps1` packages the app as `Pivot.exe`.

## Not financial advice

This is a personal learning project.
