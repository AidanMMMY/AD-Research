// Keys refer to the underlying benchmark, never to a fuzzy title or a price vendor.
export type IndexProfile = {
  name: string;
  summary: string;
  method: string;
  reading: string;
  publisher: string;
  url: string;
};

function profile(name: string, summary: string, method: string, reading: string, publisher: string, url: string): IndexProfile {
  return { name, summary, method, reading, publisher, url };
}

export const profiles: Partial<Record<string, IndexProfile>> = {
  global_nasdaq: profile('Nasdaq Composite', '覆盖纳斯达克上市的合资格普通股类证券，既有科技龙头，也有金融公司和中小企业。',
    '按市值加权，涵盖在该市场上市的美国及海外发行人。', '大公司能带动指数上涨。想判断涨势是否普遍，还要看上涨家数。纳斯达克 100 只选大型非金融企业。',
    'Nasdaq', 'https://indexes.nasdaqomx.com/index/overview/comp'),
  global_ndx: profile('Nasdaq-100', '聚焦纳斯达克上市的 100 家大型非金融企业。',
    '按修正市值加权，设有权重调整规则。', '与纳斯达克综合指数对照时，要同时考虑规模和金融行业的差异。',
    'Nasdaq', 'https://indexes.nasdaqomx.com/docs/methodology_NDX.pdf'),
  global_sp500: profile('S&P 500', '跟踪 500 家美国大型上市企业，常用作美股大盘基准。',
    '入选要考虑市值、流动性和盈利等条件，权重按自由流通市值计算。', '少数巨头可能主导走势。这里的价格指数未将现金股息再投资。',
    'S&P DJI', 'https://www.spglobal.com/spdji/en/indices/equity/sp-500/'),
  global_dow: profile('Dow Jones Industrial Average', '用 30 只美国大型蓝筹股观察美股，覆盖工业以外的多个行业。',
    '以股价加权，经除数调整拆股等公司行动。', '同样上涨 1% 时，股价较高的股票对指数点数的影响更大。',
    'S&P DJI', 'https://www.spglobal.com/spdji/en/indices/equity/dow-jones-industrial-average/'),
  global_shcomp: profile('SSE Composite', '覆盖上海证券交易所符合条件的股票与存托凭证，观察沪市整体表现。',
    '按发行股本计算市值权重，风险警示证券和新上市证券有专门的纳入规则。', '范围限于沪市。与深证成指比较时，需留意两地的行业和规模结构。',
    '上海证券交易所', 'https://www.sse.com.cn/market/sseindex/indexlist/indexdetails/indexmethods/c1/000001_000001_CN.pdf'),
  global_szse: profile('SZSE Component', '从深圳市场选取 500 家规模较大、交易活跃的公司，反映深市代表性企业的走势。',
    '兼顾市值和流动性，以自由流通量为基础加权。', '样本跨越深市不同板块，与只观察创业板的指数有不同的行业分布。',
    '深圳证券交易所', 'https://www.szse.cn/market/exponent/pandect/stock/'),
  global_csi300: profile('CSI 300', '从沪深市场选取 300 只规模大、流动性好的证券，衡量 A 股大盘表现。',
    '先筛选流动性，再按规模选样，以调整股本计算权重。', '适合作为大盘股组合的参照，小盘股的行情可能与它差异很大。',
    '中证指数', 'https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000300_Index_Methodology_cn.pdf'),
  global_hsi: profile('Hang Seng Index', '跟踪香港主板具代表性的大型、活跃股票，涵盖香港本地及内地企业。',
    '按自由流通市值加权，并限制单只成分股权重。', '港股交易的企业收入可能来自多个地区，读数不能直接代表香港本地经济。',
    '恒生指数公司', 'https://www.hsi.com.hk/static/uploads/contents/en/dl_centre/factsheets/hsie.pdf'),
  global_n225: profile('Nikkei 225', '选取东京证券交易所主要市场的 225 只代表性股票，观察日本股市。',
    '兼顾流动性和行业平衡，采用经调整的股价加权。', '调整后股价高的股票影响更大。和市值加权指数出现背离时，可先看权重差异。',
    'Nikkei', 'https://indexes.nikkei.co.jp/en/nkave/index/profile'),
  global_kospi: profile('KOSPI', '反映韩国交易所主板股票的整体走势。',
    '以主板合资格股票的市值为加权基础。', '大型企业影响突出。研究成长型中小企业时，需要另看 KOSDAQ 市场。',
    '韩国交易所', 'https://data.krx.co.kr/contents/MDC/EASY/visualController/MDCEASY201.cmd'),
  global_twse: profile('TAIEX', '跟踪台湾证券交易所上市普通股的整体价格变化。',
    '以发行量为权数，依编制规则纳入合资格普通股。', '大型权重股可能主导单日波动。上柜股票另有独立的市场指数。',
    '台湾证券交易所', 'https://investoredu.twse.com.tw/pages/TWSE_InvestmentQA.aspx?ID=1'),
  global_asx: profile('S&P/ASX 200', '覆盖澳大利亚证券交易所规模与流动性居前的 200 只股票。',
    '以自由流通市值加权，定期调整样本。', '以澳元计价。换算为人民币持有期回报时，还要计入澳元汇率变化。',
    'S&P DJI', 'https://www.spglobal.com/spdji/en/indices/equity/sp-asx-200/'),
  global_dax: profile('DAX', '跟踪德国股票市场的 40 家大型上市公司，常用报价计入股息再投资。',
    '按自由流通市值加权，设单一权重上限。这里跟踪 DAX 绩效指数。', '长期比较时应统一股息口径。直接与价格指数相比会混入股息的贡献。',
    'STOXX', 'https://stoxx.com/index/dax/'),
  global_ftse: profile('FTSE 100', '跟踪伦敦证券交易所符合英国指数系列资格的 100 家大型企业。',
    '按市值筛选，按自由流通调整后的市值分配权重。', '部分成分公司有大量海外收入。英镑变化会影响这些收入折算后的金额。',
    'FTSE Russell', 'https://www.lseg.com/en/ftse-russell/indices/ftse100'),
  global_cac: profile('CAC 40', '从巴黎泛欧交易所选取 40 只规模大、交易活跃的代表性股票。',
    '以自由流通市值加权，选样兼顾交易活跃度。', '跨国公司的海外业务会影响指数表现。观察法国本土需求还要核对收入地区分布。',
    'Euronext', 'https://live.euronext.com/sites/default/files/documentation/index-fact-sheets/CAC_40_Index_Factsheet.pdf'),
  global_nifty: profile('Nifty 50', '从印度国家证券交易所选取 50 只大型、流动性较好的股票，覆盖多个行业。',
    '按自由流通市值加权。', '与 SENSEX 存在重叠持股，同时跟踪两者时需留意重复暴露。',
    'NSE Indices', 'https://www.niftyindices.com/Factsheet/ind_nifty50.pdf'),
  global_sensex: profile('BSE SENSEX', '跟踪孟买证券交易所的 30 只大型代表性股票。',
    '从符合市值和交易要求的股票中选样，按自由流通市值加权。', '比 Nifty 50 的样本更集中。比较两者时看区间涨跌幅，点位高低没有可比性。',
    'BSE Indices', 'https://www.bseindices.com/indices-details/code/16/'),
  global_dxy: profile('U.S. Dollar Index', '衡量美元相对欧元、日元、英镑、加元、瑞典克朗和瑞士法郎的强弱。',
    '用固定权重对六组汇率作几何加权，欧元权重最大。', '指数上升表示美元对这组货币整体走强。人民币不在篮子内，美元兑人民币可以反向变化。',
    'ICE', 'https://www.ice.com/publicdocs/futures_us/ICE_Dollar_Index_FAQ.pdf'),
  us_vix: profile('Cboe Volatility Index', '从标普 500 期权报价推算市场对未来 30 天波动幅度的预期。',
    '综合多个行权价的期权报价，折算为恒定 30 天期限，以年化百分数表达。', '读数 20 表示约 20% 的年化隐含波动率。它描述波动大小，不预测涨跌方向。',
    'Cboe', 'https://www.cboe.com/tradable_products/vix/faqs'),
};
