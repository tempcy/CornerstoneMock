# 仪器知识库 — 入库工作流

仓库**只保存工作流**（本 README、转换脚本、依赖清单）。  
原始说明书、转换后的 Markdown、大图 PNG、图录均在本机 `raw/` / `markdown/` / `figures/` / `catalogs/`，**不上库**。

用 **MarkItDown** 将说明书 / PPT / Word / PDF / Excel 转为 Markdown，供 BaoClaw 检索增强。  
对装配图 / 线路图等**大图页**，另按章渲染 PNG 并生成图录（纯文字 MD 读不出图）。

## 目录

| 路径 | 入库？ | 用途 |
|------|--------|------|
| `README.md` | 是 | 本说明 |
| `convert_docs.py` | 是 | `raw/` → `markdown/` 批量转换 |
| `extract_figures_by_chapter.py` | 是 | PDF 大图检测 / 按章渲染 / 写图录 |
| `requirements-markitdown.txt` | 是 | Python 依赖 |
| `raw/` | 否（本机） | 原始文档（勿改；可按仪器分子目录） |
| `markdown/` | 否（本机） | 转换后的 `.md` |
| `figures/` | 否（本机） | 大图 PNG：`figures/<手册文件名>/<章slug>/` |
| `catalogs/` | 否（本机） | 按章图录 + `INDEX.md` 总索引 |

脚本会按需创建上述本机目录。

## 环境

```bash
cd BaoClaw/knowledge
python -m pip install -r requirements-markitdown.txt
```

> 不要用 `markitdown[all]`：Python 3.14 上会因无关 extra 的版本钉死失败。当前清单为核心包 + 文档类依赖 + 大图渲染。

验证：

```bash
python -m markitdown --help
python -c "from markitdown import MarkItDown; MarkItDown(); print('ok')"
```

## 入库步骤

1. 把 PDF / DOCX / PPTX / XLSX 放到 `knowledge/raw/`（可分子目录）。
2. 批量转 Markdown：

```bash
cd BaoClaw/knowledge
python convert_docs.py
```

或单文件：

```bash
python -m markitdown path\to\manual.pdf -o markdown/manual.md
```

3. （可选）大图按章图录：全文扫描稀疏文字页 / 图题主导页，渲染 PNG，并写 `catalogs/chNN_figures.md`：

```bash
cd BaoClaw/knowledge
python extract_figures_by_chapter.py                 # 检测 + 渲染
python extract_figures_by_chapter.py --catalog-only  # 只重建图录
python extract_figures_by_chapter.py --dry-run       # 只检测
```

默认 PDF 路径见脚本内 `DEFAULT_PDF`（指向 `raw/` 下对应手册文件名）。换手册时用 `--pdf`。

## 与智能体

- 转换后的 Markdown 供本机 BaoClaw 用 `file_reader` / 检索 skill 阅读。
- 装配 / 布线 / 大插图：先查章图录，再打开 `figures/` 下对应 PNG。
- 实时仪器数据仍走 `cornerstone_instrument` → 编排，**不要**把手册当实时状态。
