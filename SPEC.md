# csv-twinread 第一版規格（2026-12-10）

## 一句話

同一份 CSV 交給 pandas 和 DuckDB，各用**預設設定**讀一次，指出哪些欄位兩邊讀出不同的值，並列出每欄第一筆差異：資料列、原始文字、兩邊讀出的值與型別。

使用者：正在把 pandas 流程搬到 DuckDB（或反過來）的工程師，以及替他們寫程式的 coding agent。

## 範圍

**做：**
- 指令 `twinread FILE`，選項 `--json`、`--all`。
- 兩個引擎都只用預設值：`pandas.read_csv(path)` 和 `duckdb.read_csv(path)`，不傳任何參數。目的就是比較「預設行為」。
- 輸出要寫上當次使用的 pandas、DuckDB、Python 版本。

**不做（第一版）：**
- MCP server、自動修正讀檔參數、圖形介面、雲端服務。
- 第三個引擎（polars 等）。
- 「兩邊讀出一樣、但都跟原文不同」的檢查（例如兩邊都把 007 讀成 7）。之後再加。
- 大檔案的分塊處理。第一版整份讀進記憶體，README 要寫明限制。

## 套件

- PyPI 名稱：`csv-twinread`；匯入名稱 `twinread`；指令 `twinread` 和 `csv-twinread`（都指向 `twinread.cli:_entrypoint`）。
- `src/` 版面。執行期相依只有 `pandas>=2.2` 和 `duckdb>=1.1`，其餘只用標準函式庫。Python `>=3.11`。
- 用 uv 管理：`uv run pytest` 要能直接跑。開發用的 pytest 放在 `[dependency-groups] dev`。
- `uv.lock` 要 commit。鎖檔解析出的版本必須是 pandas 3.1.2、duckdb 2.0.1（測試的預期結果就是用這兩個版本實測的）。
- 檔案：
  - `src/twinread/core.py`：讀取、比對，產出報告資料結構。
  - `src/twinread/cli.py`：argparse、文字與 JSON 輸出、結束碼。
  - `src/twinread/__init__.py`：從套件中繼資料讀取版本號（目前 `0.1.1`）。

## 演算法

### 1. 讀取

1. 用 `pandas.read_csv(path)` 讀。例外要接住，記下 `type(e).__name__` 和訊息第一行，不讓程式中斷。
2. 用 `duckdb.read_csv(path)` 讀；含 glob 字元的字面路徑先跳脫。POSIX 路徑同時含字面反斜線與 glob 字元時，先複製到暫存的安全檔名，再交給 DuckDB，以免讀到另一個檔案；Windows 分隔符則先轉成 `/` 再跳脫。結果用 `.fetchall()` 取出 Python tuple；欄名用 `.columns`、型別用 `str(t) for t in .types`。例外同樣接住。
3. 原始文字：用標準函式庫 `csv.reader` 開檔（`encoding="utf-8-sig"`、`newline=""`），第一列是標題。
   - 遇到空列（`[]`）就跳過，但每一列（包括空列）都要用來推算行號。
   - 每筆資料的起始行號 ＝ 前一次 `reader.line_num` ＋ 1。多行引號欄位也照這個規則。
   - 讀檔失敗（例如解碼錯誤），或原始資料列數跟引擎列數對不上時，原始文字一律給 `None`，不要硬對。

### 2. 結構檢查（擋住就不做逐格比對）

以下情況要列進 `structure.problems`，並把 `structure.blocking` 設為 true：
- 任一引擎讀檔失敗。
- 兩邊欄數不同。
- 兩邊列數不同。

以下情況只列問題、**不擋**比對：
- 欄數相同但欄名不同，例如重複欄名時 pandas 改成 `a.1`、DuckDB 改成 `a_1`。之後一律**依位置**對齊欄位。

### 3. 逐格比對

把每一格分成四種結果：

| 結果 | 意思 |
|---|---|
| `equal` | 相同 |
| `type` | 值相同、只有型別不同 |
| `missing` | 一邊是缺值、另一邊不是 |
| `value` | 兩邊都有值，但值不同 |

先把 numpy 純量轉成 Python 物件（有 `.item()` 就呼叫）。

**缺值判斷：**
- pandas 端：`pandas.isna(x)` 為真就算缺值。
- DuckDB 端：只有 `x is None` 算缺值。DuckDB 的 `float('nan')` 不算缺值，它在 SQL 裡跟 NULL 是不同的東西。

**判斷規則（依序檢查，第一條成立就停）：**
1. 兩邊都缺值 → `equal`。
2. 只有一邊缺值 → `missing`。
3. 型別相同且 `a == b` → `equal`。
4. 一邊是 bool、另一邊是 str：
   - 字串 `strip().lower()` 屬於 `{"true","t","yes","y","1"}`，對到 True → `type`。
   - 字串屬於 `{"false","f","no","n","0"}`，對到 False → `type`。
   - 其他 → `value`。
5. 一邊是 bool、另一邊是數字：`int(bool) == 數字` → `type`，否則 `value`。
6. 兩邊都是數字（int、float、Decimal，不含 bool）：用 Python 的精確比較 `a == b`。相等 → `type`，不相等 → `value`。
   - 例：`9007199254740993 == 9007199254740992.0` 為 False，所以是 `value`。這就是 pandas 精度流失的案例。
7. 一邊是數字、另一邊是 str：
   - 字串先 `strip()`，必須符合 `^[+-]?(?:(?:0|[1-9]\d*)(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$`（沒有前導零，容許 `.5` 和 `1.`）。
   - 數字是 int 時，比較 `Decimal(s) == a`；數字是 float 時，比較 `Decimal(s) == Decimal(repr(a))`。
   - 符合格式且相等 → `type`；其他情況（例如 `"02134"` 對 `2134`）→ `value`。
8. 一邊是 `datetime.date`、`datetime.datetime` 或 `datetime.time`、另一邊是 str：
   - 先試 `s == v.isoformat()`。
   - 再試相應的 `fromisoformat(s)`，看是否等於 `v`；`time` 可接受未補零的小時、分或秒，例如 `1:05`、`10:5:7`。超過微秒的非零小數秒若被截斷，判為 `value`。
   - 任一成立 → `type`，否則 `value`。
   - pandas 的 Timestamp 先用 `.to_pydatetime()` 轉換。
9. 其他情況：`str(a) == str(b)` → `type`，否則 `value`。

### 4. 欄位彙總

每一欄要輸出：
- `pandas_type`：`str(dtype)`。
- `duckdb_type`：DuckDB 型別字串。
- `missing_cells`、`value_cells`：各種結果的格數。
- `first`：第一個 `missing` 或 `value` 的儲存格，沒有就是 `null`。

`first` 的欄位：
- `row`：資料列序號，從 1 開始，不含標題。
- `line`：該筆資料在檔案中的起始行號。
- `raw`：原始文字或 `null`。
- `pandas`、`duckdb`：值用 `repr` 產生的字串；帶時區的 datetime 先轉成 UTC 再產生字串；缺值寫成 `null`。
- `pandas_py_type`、`duckdb_py_type`：Python 型別名稱。
- `kind`：`missing` 或 `value`。

欄位的 `kind` 依序判斷：
1. `value_cells > 0` → `"value"`。
2. 否則 `missing_cells > 0` → `"missing"`。
3. 否則兩邊型別「類別」不同 → `"type"`。
4. 否則 → `"equal"`。

型別類別對照：

| 類別 | pandas dtype | DuckDB 型別 |
|---|---|---|
| `int` | int* | TINYINT、SMALLINT、INTEGER、BIGINT、HUGEINT、U* |
| `float` | float* | FLOAT、DOUBLE、DECIMAL(...) |
| `str` | object、str、string | VARCHAR |
| `bool` | bool、boolean | BOOLEAN |
| `date` | — | DATE |
| `datetime` | datetime64* | TIMESTAMP* |
| `other` | 其他 | 其他 |

### 5. 輸出與結束碼

JSON（`--json`）的結構如下：

```json
{
  "file": "tests/fixtures/edge.csv",
  "versions": {"pandas": "3.1.2", "duckdb": "2.0.1", "python": "3.13.1", "twinread": "0.1.1"},
  "structure": {
    "blocking": false,
    "problems": [],
    "pandas": {"rows": 4, "columns": ["id", "..."], "error": null},
    "duckdb": {"rows": 4, "columns": ["id", "..."], "error": null}
  },
  "columns": [
    {"index": 1, "pandas_name": "zip", "duckdb_name": "zip", "pandas_type": "int64", "duckdb_type": "VARCHAR",
     "kind": "value", "missing_cells": 0, "value_cells": 2, "cells": null,
     "first": {"row": 1, "line": 2, "raw": "02134", "pandas": "2134", "duckdb": "'02134'",
               "pandas_py_type": "int", "duckdb_py_type": "str", "kind": "value"}}
  ],
  "summary": {"value_columns": 4, "missing_columns": 2, "type_columns": 2, "equal_columns": 4}
}
```

- `columns` 列出所有欄位，包含 equal 的欄位。
- 加 `--all` 時，每欄的 `cells` 列出所有 `missing` 和 `value` 儲存格，格式同 `first`；沒加時 `cells` 為 `null`。

**文字輸出（預設）：**
- 第一行：檔名與三個版本號。
- 第二行：兩邊的列數與欄數。
- 接著列出值不同的欄位（`value`／`missing`），每欄一行：欄名、兩邊型別、差異格數、第一筆的列號、行號、原文、兩邊的值。
- 再列只有型別不同的欄位。
- 結構問題要放在最前面。
- 兩邊完全一致時印一行 `pandas and DuckDB agree on every cell.`
- 文字輸出用英文（公開工具）。

**結束碼：**

| 碼 | 情況 |
|---|---|
| 0 | 沒有 `value`／`missing` 欄位，也沒有結構問題。只有型別不同仍算 0 |
| 1 | 有 `value`／`missing` 欄位，或有不擋比對的結構問題（例如欄名不同） |
| 2 | 結構檢查擋住比對（任一引擎讀檔失敗、欄數不同、列數不同） |
| 3 | 找不到檔案或參數錯誤 |
| 4 | 報告無法寫到 stdout |

## 驗收：測試資料與預期結果（pandas 3.1.2、duckdb 2.0.1 實測）

測試資料在 `tests/fixtures/`。測試要逐欄核對下表，不能只看結束碼。

**`edge.csv` → 結束碼 1：**

| 欄位 | kind | missing_cells | value_cells | first（row, line, raw） |
|---|---|---:|---:|---|
| id | equal | 0 | 0 | — |
| zip | value | 0 | 2 | 1, 2, `02134`（pandas 2134，DuckDB '02134'）。10001、94105 那兩格是 `type` |
| code | value | 0 | 3 | 1, 2, `007`。`100` 那格是 `type` |
| status | missing | 3 | 0 | 1, 2, `NA` |
| amount | equal | 0 | 0 | —（float64 對 DOUBLE；空白格兩邊都缺值） |
| big_id | value | 0 | 3 | 1, 2, `9007199254740993`（pandas 9007199254740992.0）。第 3 列兩邊都缺值 |
| when_iso | type | 0 | 0 | —（str 對 DATE） |
| when_us | equal | 0 | 0 | — |
| flag | equal | 0 | 0 | — |
| yn | type | 0 | 0 | —（str 對 BOOLEAN；yes→True 算 `type`） |
| name | equal | 0 | 0 | —（前後空白兩邊都保留） |
| note | missing | 2 | 0 | 2, 3, `N/A`。第 3 列兩邊都缺值；第 4 列是 `nan` |

summary：`value_columns` 3、`missing_columns` 2、`type_columns` 2、`equal_columns` 5。

**其他測試資料：**

| 檔案 | 結束碼 | 重點 |
|---|---:|---|
| `blank_diff.csv` | 1 | 欄 b 是 missing，first 為 row 2、line 4、raw `NA`（空列要算進行號） |
| `blank.csv` | 0 | 兩邊都跳過空列 |
| `bom.csv` | 0 | 欄名是 `a`，不是 `﻿a` |
| `multiline.csv` | 0 | 多行引號欄位 |
| `ok.csv` | 0 | 文字輸出包含 `agree on every cell` |
| `dup.csv` | 1 | 欄名不同（`a.1` 對 `a_1`），列進 problems、不擋比對；所有欄 equal |
| `semi.csv` | 2 | 欄數不同（pandas 1 欄、DuckDB 2 欄） |
| `ragged.csv` | 2 | pandas 讀檔失敗（ParserError），error 欄位有值 |

另外還要測：
- 比對函式的單元測試：上面九條規則各至少一個案例，包含 DuckDB 端的 `float('nan')` 對 pandas 缺值要判為 `missing`。
- 指令層的測試：用 subprocess 跑 `twinread`，檢查文字輸出和 `--json`；檔案不存在時結束碼是 3。
- 每個測試要先確認自己會失敗：把對應規則改壞時測試要變紅。

## 之後（不在第一版）

- MCP 包裝。
- 「兩邊都跟原文不同」的檢查。
- polars。
- 大檔分塊。
- 提示建議用哪個讀檔參數修正，例如 `dtype={"zip": str}`、`keep_default_na=False`、`all_varchar=true`。
