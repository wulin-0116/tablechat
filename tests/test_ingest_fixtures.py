"""D10 第 1 步：只检查测试数据本身生成得对。后面的步骤会在这些 fixture 上写真正的测试。"""

import openpyxl
import pytest

from tablechat.ingest import IngestError


def test_package_importable():
    assert issubclass(IngestError, Exception)


def test_sales_csv_encoding(sales_csv):
    raw = sales_csv.read_bytes()
    if "gbk" in sales_csv.name:
        with pytest.raises(UnicodeDecodeError):
            raw.decode("utf-8")  # GBK 文件按 UTF-8 解码必须失败，否则这个用例测不到编码识别
    elif "sig" in sales_csv.name:
        assert raw.startswith(b"\xef\xbb\xbf")
    else:
        assert not raw.startswith(b"\xef\xbb\xbf")


def test_percent_xlsx_stores_fraction(percent_xlsx):
    c = openpyxl.load_workbook(percent_xlsx)["指标"]["B2"]
    assert c.value == 0.125 and "%" in c.number_format


def test_multi_sheet_has_empty_sheet(multi_sheet_xlsx):
    wb = openpyxl.load_workbook(multi_sheet_xlsx)
    assert wb.sheetnames == ["订单", "客户", "备注"]
    assert wb["备注"].max_row == 1 and wb["备注"]["A1"].value is None


def test_windows_names_kept_by_excel(windows_names_xlsx):
    names = openpyxl.load_workbook(windows_names_xlsx).sheetnames
    assert {"CON", "a<b>|c", "订单", "订单 "} <= set(names)
