# PDF to Excel Workbench

[简体中文](README.md)

An overseas bid often starts with a borderless PDF. This local workbench lets you compare the extracted rows with the source before handing the sheet to a pricing team.

## Run on Windows

Use Python 3.11 or 3.12 from the project root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 8795
```

Open <http://127.0.0.1:8795> and try the [two-page fictional example](samples/example-boq.pdf). Check the ceiling diffuser, quantity 18 and amount 810, in the exported spreadsheet. Review page breaks and units before relying on values. OCR is available for scans. Online translation is optional and can disclose content to the selected provider.

Keep the service on the loopback interface. It reads local file paths and retains working copies.

## Example regression

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```