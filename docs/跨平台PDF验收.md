# 跨平台 PDF 验收

## 验收环境

- 日期：2026-07-19
- 平台：Ubuntu 24.04（WSL2）
- Python：3.12.3
- ReportLab：5.0.0
- pypdf：6.14.2
- Poppler：24.02.0
- 中文字体：文泉驿正黑 `wqy-zenhei.ttc`

## 发现与修复

Ubuntu 的 `fonts-noto-cjk` 可以被 fontconfig 找到，但其默认 TTC 使用 PostScript
轮廓，ReportLab `TTFont` 会报 `postscript outlines are not supported`，不能作为直接
嵌入方案。验收改用 TrueType 轮廓的 `fonts-wqy-zenhei`。

同时发现文泉驿正黑不覆盖原 PDF 列表使用的特殊项目符号；项目符号已改为 ASCII 连字符，
避免文本提取出现空字节，并符合跨字体、跨阅读器的稳健输出要求。

## 自动验收

PDF 导出现在会在写入后重新读取并检查：

1. 至少包含标题页和一页正文。
2. 标题页包含剧本标题。
3. 每个正文页包含标题页眉和连续的“第 N 页”页码。
4. 提取文本不含替换字符或空字节。
5. PDF 至少包含一个实际嵌入的字体文件。

Windows 相关 PDF、字体和 CLI 测试通过。Ubuntu 中同一组 PDF 测试通过，并使用已有三部
结构化剧本重新生成 46、41、41 页 PDF；生成过程会逐页执行上述验证。

Poppler `pdffonts` 显示文泉驿正黑为 TrueType，`emb/sub/uni` 均为 `yes`。另使用
`pdftoppm` 渲染第一部标题页、第 23 页和第 46 页，目视确认中文、页眉、正文、转场和页码
没有乱码、裁切或重叠。
