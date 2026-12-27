# 海外清单 PDF 转 Excel 工作台

[English](README.en.md)

我做海外报价时，收到的大多是 PDF 清单。无框表格常把品名、数量、单价挤到一列，转完还要逐页对齐，甚至先给 PDF 画线。我把识别、校对和导出放在同一个本地工作台里。

1. 拖入 PDF，先尝试解析文字和表格，扫描件可用 OCR。
2. 对照原页修正行列边界和内容。有翻译需要时再启用术语表或翻译服务。
3. 导出 XLSX，在 Excel 里继续核价。发出前请回查合计、单位和跨页表头。

## 在 Windows 上启动

使用 Python 3.11 或 3.12，在源码根目录运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --host 127.0.0.1 --port 8795
```

打开 <http://127.0.0.1:8795>。下次可双击 `启动工作台.bat`。先选择内置的[两页虚构清单](samples/example-boq.pdf)，试着找出数量为 18、金额为 810 的风口，再导出工作簿核对。

服务支持按本机路径打开文件，只应在自己信任的电脑上以回环地址运行。作业文件会保留在本地。部分翻译服务需要联网，处理保密报价时请先确认数据授权。

## 示例回归

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```