# RobotApp Email Baseline

Recorded on branch `feat/devloop-email-codes` before any code changes.

## Measure commands

```powershell
Set-Location C:\Users\child\PROJECTS\RobotApp-devloop-codes
$env:PYTEST_DISABLE_PLUGIN_AUTOLOAD = "1"
$env:PYTHONPATH = "C:\Users\child\PROJECTS\RobotApp-devloop-codes;C:\Users\child\PROJECTS\RobotApp\.venv\Lib\site-packages"
python -m pytest -q --tb=no
python -m pytest -v --tb=short tests/test_account_flows.py tests/test_login_flow.py tests/test_login_identity.py tests/test_login_policy.py
```

## Baseline results (2026-12-15)

- Full suite (`python -m pytest -q --tb=no`): exit `0`, `1298` collected, `1298` passed, `0` failed (`16m04s`).
- Targeted account/login suite: exit `0`, `54` passed, `0` failed (`65.81s`).
