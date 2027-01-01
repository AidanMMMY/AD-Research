# 八国媒体入口与文章样本

2027 年 1 月 1 日 21:16–21:19 北京时间。从 Mac 按[已有英文财经](../../app/services/news/sources/en_fin_batch.py)、[中文博客](../../app/services/news/sources/zh_blog_batch.py)、[东亚及东南亚](../../app/services/news/sources/zh_media_batch.py)和[全球目录](../../app/services/news/world_feeds.py)选了六个入口，另列印度、俄罗斯两个候选。代码里有地址不证明生产已成功采集。生产库同窗只读对照另列。没有更改生产来源或启动历史抓取。

使用可识别的 AlloyResearch-SourceReview/1.0，在访问前检查 robots.txt。按页面链接和明示跳转选取样本，每站至多选一篇。部分页面为核对正文边界二次取读同一 URL。拒访或超时即停，不登录、不调用模型、不保存原文。下列时间统一为北京时间，采用 RSS 首项发布时刻，不能替代平台首次可用时间。七个订阅入口返回可解析条目，其中五个对应文章页面可读，三篇有明确的正文段落区和可辨认的段尾，两篇末尾混有其他内容。这个小样本不衡量媒体质量、全国覆盖或历史可用率。

| 国家及机构身份 | 入口和实测 | 文章与处理 |
|---|---|---|
| 美国 · [PBS](https://www.pbs.org/about/about-pbs/) 私立非营利公共电视网络 | [经济 RSS](https://www.pbs.org/newshour/feeds/rss/economy) 对应 `enf_pbseconomy`。20 条，首项摘要 165 字符，1 月 1 日 02:39:13 | [失业救济申请报道](https://www.pbs.org/newshour/economy/unemployment-benefit-applications-rise-slightly-but-stay-near-historic-lows)页面时间相符，Christopher Rugaber、美联社署名。内层正文 9 段约 1,420 字符，完整句结束，外层含作者介绍。RSS 标示保留权利。发布载体 PBS 和原稿 AP 分开，不算两个独立信源 |
| 英国 · [BBC](https://www.gov.uk/government/organisations/bbc/about) 公共广播机构 | [旧简体入口](https://www.bbc.com/zhongwen/simp/index.xml) 对应 `zhb_bbcchinese`，302 转[简体订阅](https://feeds.bbci.co.uk/zhongwen/simp/rss.xml)，再 301 转[繁体订阅](https://feeds.bbci.co.uk/zhongwen/trad/rss.xml)。38 条，首项摘要 57 字符，1 月 1 日 14:00:16 | [中文报道](https://www.bbc.com/zhongwen/articles/cv622jp56npzo/trad)页面发布时间相符，謝全恩（Osmond Chia）署名。有正文，主区域还含视频、其他日期及文末 AI 使用说明，未确认独立末段。按真实语种和版本去重 |
| 德国 · [ARD](https://www.ard.de/die-ard/aufgaben-der-ard/gemeinsame-journalistische-grundsaetze-der-ard-100.html) 公共广播体系，Tagesschau | [经济订阅](https://www.tagesschau.de/wirtschaft/index~rss2.xml) 对应 `global_tagesschau_biz`，属平台仅链接组。28 条，首项描述 213 字符，encoded 仅 218 字符，1 月 1 日 17:10:58 | [市场展望](https://www.tagesschau.de/wirtschaft/boerse/jahresausblick-100.html)页面署名 Claudia Wehrle、ARD 财经编辑部，外层 26 段含影音日期等，未可靠划分末段。保留链接，不能将 encoded 直接当全文 |
| 日本 · [NHK](https://whc.unesco.org/en/nhk) 公共广播机构 | [经济订阅](https://www3.nhk.or.jp/rss/news/cat6.xml) 同时配置为日语 `zhm_nhk_econ` 和英语 `enf_nhkbiz`。98 条，首项描述 103 字符，时间竟为 **2026 年 8 月 8 日 19:55:50** | [首项](http://www3.nhk.or.jp/news/html/20260808/k10015200331000.html) 给出 HTTP 链接，浏览工具未读到对应正文。作者及段尾未知。单条日期不足以证明已停更。优先查最新有效日期、是否存替代源及重复调度，不能当作英日双语两个源 |
| 韩国 · [韩联社](https://en.yna.co.kr/aboutus/yonhapnews) 综合通讯社，承担公共信息职能 | [新闻订阅](https://www.yna.co.kr/rss/news.xml) 对应 `zhm_yna`，120 条，首项描述 57 字符，1 月 1 日 21:12:24。作者栏为气象新闻类别 | [链接](https://www.yna.co.kr/view/AKR20270101069700527)。订阅响应出现禁止未经授权转载、再分发及 AI 学习和使用的韩文声明。停在订阅检查，未继续抓正文，不推断具名记者。[既有翻译限制](../../app/services/news/translation_input.py)应与其他模型入口分别核查，不能因清洗去掉声明而放行 |
| 新加坡 · [Mediacorp 旗下 CNA](https://contentdistribution.mediacorp.sg/pages/about-us) 英文新闻网络，媒体集团经营 | [商业订阅](https://www.channelnewsasia.com/api/v1/rss-outbound-feed?_format=xml&category=6936) 对应 `zhm_cna_biz`。20 条，首项描述为空，1 月 1 日 19:53:11 | [数字钱包服务事件](https://www.channelnewsasia.com/business/binance-wallet-suspends-crypto-relay-services-after-security-incident-6745831)页面发布时间相符，正文区 7 段约 867 字符，末段为采编信息，编辑 Kirsten Donovan。页面有 Reuters 标识，需核供稿链，不能仅以图片版权认定原发。整篇 article 含聊天软件推广，不作正文 |
| 印度 · [Akashvani / All India Radio](https://prasarbharati.gov.in/en/akashvani/) 公共广播 | [News on AIR 候选入口](https://www.newsonair.gov.in/feed/) 301 转[目标域](https://newsonair.gov.in/feed/)，随后读取超时 | 未取得可解析条目。日期、原发、署名、使用范围和末段均未知。留待常规网络窗口复测，未将超时记作空源 |
| 俄罗斯 · [塔斯社](https://tass.com/today) 国有通讯社 | [英文订阅候选](https://tass.com/rss/v2.xml) 47 条，首项描述 83 字符，1 月 1 日 21:12:33 | [事件报道](https://tass.com/emergencies/2244103) 正文区约 254 字符，3 段，末段明确事发后尚无官方评论。未读到个人作者。应区分机构发稿、转述来源与独立确认，不能遗漏末段不确定性 |

## ECS 生产窗口对照

主线程只读核实。北京时间 2026 年 12 月 25 日 21:00 至 2027 年 1 月 1 日 21:00，按发布时间入窗、截止前已入库、去重。下表只列指定来源，最近日期均为 1 月 1 日。非空没有验证完整性、时点一致性、署名及用途权限。网页抽样在 21:00 之后，韩联社首条在生产窗口外。

| 来源 | 去重条数 | 正文栏非空 | 最近发布时间 |
|---|---:|---:|---|
| enf_pbseconomy | 5 | 0 | 02:39 |
| zhb_bbcchinese | 47 | 47 | 17:25 |
| global_tagesschau_biz | 33 | 0 | 17:10 |
| zhm_nhk_econ | 0 | 0 | — |
| enf_nhkbiz | 0 | 0 | — |
| zhm_yna | 923 | 923 | 20:16 |
| zhm_cna_biz | 91 | 91 | 19:53 |

PBS 现场可见正文但生产同窗无入库正文，优先核对实际 URL、许可和抓取回执。德国目录的空正文与仅链接策略相符。NHK 两个 ID 同窗均未见有效新增，与抽样中过旧的首项并列记录。韩联社即便已有正文仍须核限制，不能从非空推断已进入模型。

## 处理次序

1. **立即隔离或核对**。韩联社的限制声明按原始订阅及版本保留，对所有自动分析入口核实。德国保持仅链接。NHK 同址双配置及过期风险已核生产窗口，待查源站最近有效日期与调度。BBC 核实际跳转和同稿语言版本。
2. **先查现有入口**。PBS、CNA 优先核页面区块末段、许可与署名，按实际供稿方和事件去重。BBC、Tagesschau 的页面导航和嵌入视频日期不能当作文章时间。仅抽取成功不能证明完整、可靠或具有长期存储权限。
3. **候选待办**。塔斯社待查用途与原稿链接，印度广播待网络复核。所有新增订阅与历史回填均未开启。国有、公共广播、商业经营及通讯社是不同维度，具体报道还需记录原发、转载、引述及冲突信息，不能按国别自动加权。
