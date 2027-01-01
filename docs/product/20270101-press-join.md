# 杭州日报跨版文章核对 · 2027 年 1 月 1 日

[前次抽样](20270101-cn-press.md)定位的《杭州市“桂宝公益伞联盟”成立》，按刊期导航重新寻找同题目录项和正文。两版可拼成一篇待核稿。没有录入生产，也没有作为两篇独立消息计算。

## 真实回放

北京时间 21:19–21:23，在 Mac 用 AlloyResearch-SourceReview/1.0 做单次公开读取和内存复核。HTTPS robots.txt 返回 404，没有据此推定存储或转载授权。除 7 个核对页面，还单独检查了一版版面视图以确定导航。没有访问 PDF、执行站点脚本、使用登录凭据、调用模型或转存原文。进程已退出。

从[本期版面导航](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/page_list_20270101.html)进入，目录中的标题、两个正文标题、报纸名和刊期一致。首版指向第 2 版，第 2 版回指第 1 版。解析器每个链接只读一次，未手工指定续篇地址。

| 版次及原始来源 | 原始段落 | 原始字符 | 段落位置 | 原始文本 SHA-256 前缀 |
|---|---:|---:|---|---|
| [A01](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/page_detail_1_20270101A01.html) · [目录](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_list_1_20270101A01.html) · [稿件](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_detail_1_20270101A014.html) | 4 | 533 | 1、2、3 | f59005e3fe15 |
| [A02](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/page_detail_1_20270101A02.html) · [目录](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_list_1_20270101A02.html) · [稿件](https://hzdaily.hangzhou.com.cn/hzrb/2027/01/01/article_detail_1_20270101A0210.html) | 4 | 240 | 2、3 | 49890f428ca7 |

两版各有一个空白段。去掉各 7 字的转版标记，剩 5 段 759 字。段落去首尾空白、无分隔串接后 SHA-256 为 `514abd3d45fdda6c098cb70ae429548641807e3084f5f895d4114bd6e962bb66`。没有删除正文中的相似句子。将二版回指临时改为第三版后，返回 `isolated / backlink`，无任何正文输出。此次没有核对图片、纸版印刷内容、访问权益或第一次在线发表时刻。

## 适用边界

[核对器](../../app/services/news/print_continuation.py)仅支持该报 A 版当前静态布局。每篇最多 4 个递增版，单页上限 1 MB、256 段。只接受同刊期目录里明确给出的文件名，关闭任意 URL、跨域、跨日期及 PDF 路径。重复标题和空白独立处理，只合并接缝处逐字相同的连续完整段落，同时保留两个出处。无唯一匹配、缺页、回环、逆序、方向冲突、访问提示、非纯段落结构、疑似截断均保留隔离。通过也只记作 `joined_for_review`，不自动作为合格全文。

[脚本](../../scripts/cn_press_join.py)只读使用方已获授权的单期快照目录，保留该期原始 HTML 文件名。输出 JSON 仅含回执与位置，不发起网络请求。使用 `python -m scripts.cn_press_join 目录 --issue 2027-01-01 --title '杭州市“桂宝公益伞联盟”成立'`。未配置自动抓取、历史回填或平台发布。

[专项用例](../../scripts/test_cn_press_join.py)和原有地方报抽样用例合计 36 项通过，含两至四版、完全相同与标点差别、来源位置、额外候选、日期错位、访问限制、恶意文件名、缺版与超限。Ruff 通过。
