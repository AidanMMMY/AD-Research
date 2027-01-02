import { Badge, Space, Tag, Tooltip } from 'antd';
import { useNavigate } from 'react-router-dom';
import {
  StarFilled,
  LinkOutlined,
  FilterOutlined,
  BookFilled,
  BookOutlined,
} from '@ant-design/icons';
import { leadOnly, leadReason } from '@/utils/newsEvidence';
import { SENTIMENT_COLORS, SENTIMENT_LABELS, formatSentimentScore } from '@/utils/sentiment';
import type {
  NewsArticle,
  NewsMarket,
  ImportanceLevel,
} from '@/types/news';
import InstrumentCodeTag from '@/components/InstrumentCodeTag';
import ThemeTag from '@/components/ThemeTag';
import type { ThemeTagVariant } from '@/components/ThemeTag';
import {
  formatDateTimeSeconds,
  formatRelative as formatRelativeTz,
} from '@/utils/datetime';
import './NewsCard.css';

/**
 * Shared news-article card — extracted from ``pages/News/index.tsx``
 * (2026-08-02, learning-center sprint) so the /learning 知识库 feed can
 * render the exact same card without duplicating ~200 lines.
 *
 * The card styles (``.ad-news-card*``) live in the global stylesheet
 * ``styles/global/pages-tools.css``, so no CSS moves with this file.
 *
 * This module also hosts the shared news meta helpers the detail
 * preview needs (``NewsPreview.tsx`` imports them from here):
 * ``SOURCE_LABELS`` / ``MARKET_BADGE`` / ``EventCategoryTag`` /
 * ``ImportanceStars`` / ``formatBigNumber``.
 */

export const MARKET_BADGE: Record<NewsMarket, { variant: ThemeTagVariant; label: string }> = {
  cn_a: { variant: 'neutral', label: 'A 股' },
  us: { variant: 'accent', label: '美股' },
  crypto: { variant: 'warning', label: '加密' },
  macro: { variant: 'neutral', label: '全球' },
  global: { variant: 'accent', label: '全球' },
};

/**
 * Map an ``event_category`` value to a visual tag variant. Political /
 * macro categories get a coloured Tag so the eye lands on them
 * immediately in a feed dominated by earnings headlines; the legacy
 * categories stay neutral grey.
 */
const EVENT_CATEGORY_VARIANT: Record<string, ThemeTagVariant> = {
  geopolitics: 'warning',
  central_bank: 'neutral',
  election: 'neutral',
  trade_war: 'error',
  sanction: 'neutral',
  earnings: 'default',
  regulation: 'default',
  macro: 'default',
};

export const EVENT_CATEGORY_LABELS: Record<string, string> = {
  unclassified: '未分类',
  labor: '就业与劳资', disaster: '灾害与事故', health: '公共卫生', supply: '供需与物流',
  discovery: '科研突破', social: '社会事件', culture: '文化活动', consumer: '消费变化',
  geopolitics: '地缘',
  central_bank: '央行',
  election: '选举',
  trade_war: '贸易战',
  sanction: '制裁',
  earnings: '财报',
  'm&a': '并购',
  product: '产品',
  macro: '宏观',
  regulation: '监管',
  guidance: '指引',
  analyst: '分析师',
  legal: '法律',
  rumor: '传闻',
  other: '其他',
};

/** Render an event_category as a coloured Tag (with Chinese label). */
export function EventCategoryTag({ value }: { value: string | null }) {
  if (!value) return null;
  const variant = EVENT_CATEGORY_VARIANT[value] ?? 'default';
  const label = EVENT_CATEGORY_LABELS[value] ?? value;
  return (
    <ThemeTag variant={variant} className="ad-event-tag">
      {label}
    </ThemeTag>
  );
}

export const SOURCE_LABELS: Record<string, { emoji: string; label: string }> = {
  enf_motleyfool: { emoji: '🌐', label: 'The Motley Fool' },
  zhm_thesun: { emoji: '🌐', label: 'The Sun Daily · 马来西亚' },
  huxiu: { emoji: '📰', label: '虎嗅' },
  global_retail_dive: { emoji: '🌐', label: 'Retail Dive' },
  global_modern_retail: { emoji: '🌐', label: 'Modern Retail' },
  global_foodnavigator: { emoji: '🌐', label: 'FoodNavigator' },
  global_smith_art: { emoji: '🌐', label: 'Smithsonian · 艺术与文化' },
  global_artnews: { emoji: '🌐', label: 'ARTnews' },
  global_variety: { emoji: '🌐', label: 'Variety' },
  global_medium_consumer: { emoji: '🌐', label: 'Medium · 消费者行为' },
  global_aesthetics_journal: { emoji: '🌐', label: 'Aesthetics Journal' },
  global_medium_culture: { emoji: '🌐', label: 'Medium · 网络文化' },
  global_petfoodindustry: { emoji: '🌐', label: 'Petfood Industry' },
  global_vet_practice: { emoji: '🌐', label: 'Veterinary Practice News' },
  global_medium_creator: { emoji: '🌐', label: 'Medium · 创作者经济' },
  global_homehealthcare: { emoji: '🌐', label: 'Home Health Care News' },
  global_care_environment: { emoji: '🌐', label: 'The Care Home Environment' },
  global_medium_design: { emoji: '🌐', label: 'Medium · 设计' },
  global_freightwaves: { emoji: '🌐', label: 'FreightWaves' },
  global_shippingfreight: { emoji: '🌐', label: 'Shipping and Freight Resource' },
  global_smartcities: { emoji: '🌐', label: 'Smart Cities Dive' },
  global_packaging_gateway: { emoji: '🌐', label: 'Packaging Gateway' },
  global_skift: { emoji: '🌐', label: 'Skift' },
  global_musicbiz: { emoji: '🌐', label: 'Music Business Worldwide' },
  global_dezeen: { emoji: '🌐', label: 'Dezeen' },
  global_k12dive: { emoji: '🌐', label: 'K-12 Dive' },
  global_highered: { emoji: '🌐', label: 'Higher Ed Dive' },
  global_scinews: { emoji: '🌐', label: 'Science News' },
  global_quanta_mag: { emoji: '🌐', label: 'Quanta Magazine' },
  global_eos_science: { emoji: '🌐', label: 'Eos' },
  global_pv_mag: { emoji: '🌐', label: 'pv magazine' },
  global_labor_notes: { emoji: '🌐', label: 'Labor Notes' },
  global_nieman: { emoji: '🌐', label: 'Nieman Lab' },
  global_ecobusiness: { emoji: '🌐', label: 'Eco-Business' },
  global_techcabal: { emoji: '🌐', label: 'TechCabal' },
  global_mexicodaily: { emoji: '🌐', label: 'Mexico News Daily' },
  global_dialogueearth: { emoji: '🌐', label: 'Dialogue Earth' },
  global_lowy_interp: { emoji: '🌐', label: 'Lowy · The Interpreter' },
  global_wired_science: { emoji: '🌐', label: 'WIRED · Science' },
  global_africa_arg: { emoji: '🌐', label: 'African Arguments' },
  global_africa_who: { emoji: '🌐', label: 'WHO · 非洲' },
  global_nairametrics: { emoji: '🌐', label: 'Nairametrics' },
  global_joyonline: { emoji: '🌐', label: 'MyJoyOnline' },
  global_ug_independent: { emoji: '🌐', label: 'The Independent · Uganda' },
  global_aps_senegal: { emoji: '🌐', label: 'APS · Sénégal' },
  global_egyptstreets: { emoji: '🌐', label: 'Egyptian Streets' },
  global_alquds: { emoji: '🌐', label: 'Al-Quds Al-Arabi' },
  global_gulfbusiness: { emoji: '🌐', label: 'Gulf Business' },
  global_saudigazette: { emoji: '🌐', label: 'Saudi Gazette' },
  global_trt_news: { emoji: '🌐', label: 'TRT Haber' },
  global_hindu_industry: { emoji: '🌐', label: 'The Hindu · Industry' },
  global_brecorder: { emoji: '🌐', label: 'Business Recorder' },
  global_fulcrum: { emoji: '🌐', label: 'Fulcrum · ISEAS' },
  global_asean_org: { emoji: '🌐', label: 'ASEAN' },
  global_bharian: { emoji: '🌐', label: 'Berita Harian' },
  global_thanhnien_biz: { emoji: '🌐', label: 'Thanh Niên · Kinh tế' },
  global_detik_news: { emoji: '🌐', label: 'detikNews' },
  global_cnnid_biz: { emoji: '🌐', label: 'CNN Indonesia · Ekonomi' },
  global_rappler: { emoji: '🌐', label: 'Rappler' },
  global_prachachat: { emoji: '🌐', label: 'Prachachat' },
  global_laotiantimes: { emoji: '🌐', label: 'Laotian Times' },
  global_irrawaddy: { emoji: '🌐', label: 'The Irrawaddy' },
  global_yna_kr_biz: { emoji: '🌐', label: '韩联社 · 经济' },
  global_cns_society: { emoji: '🌐', label: '中国新闻网 · 社会' },
  global_cns_culture: { emoji: '🌐', label: '中国新闻网 · 文化' },
  global_cns_world: { emoji: '🌐', label: '中国新闻网 · 国际' },
  global_abc_au: { emoji: '🌐', label: 'ABC Australia' },
  global_rnz_biz: { emoji: '🌐', label: 'RNZ · Business' },
  global_rnz_pacific: { emoji: '🌐', label: 'RNZ · Pacific' },
  global_poder360: { emoji: '🌐', label: 'Poder360' },
  global_infomoney: { emoji: '🌐', label: 'InfoMoney' },
  global_g1_biz: { emoji: '🌐', label: 'G1 · Economia' },
  global_brasil_biz: { emoji: '🌐', label: 'Agência Brasil · Economia' },
  global_voices_caribbean: { emoji: '🌐', label: 'Global Voices · Caribbean' },
  global_ansa_econ: { emoji: '🌐', label: 'ANSA · Economia' },
  global_ansa_mondo: { emoji: '🌐', label: 'ANSA · Mondo' },
  global_lemonde_econ: { emoji: '🌐', label: 'Le Monde · Économie' },
  global_f24_africa: { emoji: '🌐', label: 'France 24 · Afrique' },
  global_rfi_africa: { emoji: '🌐', label: 'RFI · Afrique' },
  global_tagesschau_biz: { emoji: '🌐', label: 'Tagesschau · Wirtschaft' },
  global_spiegel_ausland: { emoji: '🌐', label: 'DER SPIEGEL · Ausland' },
  global_polandnotes: { emoji: '🌐', label: 'Notes from Poland' },
  global_timesca: { emoji: '🌐', label: 'Times of Central Asia' },
  global_ocmedia: { emoji: '🌐', label: 'OC Media' },
  global_ips_global: { emoji: '🌐', label: 'Inter Press Service' },
  global_bellingcat: { emoji: '🌐', label: 'Bellingcat' },
  global_open_thisiscolossal: { emoji: '🌐', label: 'Colossal' },
  global_open_openculture: { emoji: '🌐', label: 'Open Culture' },
  global_open_artforum: { emoji: '🌐', label: 'Artforum' },
  global_open_lithub: { emoji: '🌐', label: 'Literary Hub' },
  global_open_themillions: { emoji: '🌐', label: 'The Millions' },
  global_open_theparisreview: { emoji: '🌐', label: 'The Paris Review' },
  global_open_aeon: { emoji: '🌐', label: 'Aeon' },
  global_open_daily: { emoji: '🌐', label: 'JSTOR Daily' },
  global_open_atlasobscura: { emoji: '🌐', label: 'Atlas Obscura' },
  global_open_americantheatre: { emoji: '🌐', label: 'American Theatre' },
  global_open_pitchfork: { emoji: '🌐', label: 'Pitchfork' },
  global_open_rollingstone: { emoji: '🌐', label: 'Rolling Stone' },
  global_open_indiewire: { emoji: '🌐', label: 'IndieWire' },
  global_open_hollywoodreporter: { emoji: '🌐', label: 'The Hollywood Reporter' },
  global_open_deadline: { emoji: '🌐', label: 'Deadline' },
  global_open_cartoonbrew: { emoji: '🌐', label: 'Cartoon Brew' },
  global_open_reactormag: { emoji: '🌐', label: 'Reactor' },
  global_open_comicsbeat: { emoji: '🌐', label: 'The Comics Beat' },
  global_open_nintendolife: { emoji: '🌐', label: 'Nintendo Life' },
  global_open_boardgamegeek: { emoji: '🌐', label: 'BoardGameGeek' },
  global_open_runnersworld: { emoji: '🌐', label: 'Runner’s World' },
  global_open_bikepacking: { emoji: '🌐', label: 'BIKEPACKING' },
  global_open_roadandtrack: { emoji: '🌐', label: 'Road & Track' },
  global_open_wornandwound: { emoji: '🌐', label: 'Worn & Wound' },
  global_open_theindustry: { emoji: '🌐', label: 'TheIndustry.fashion' },
  global_open_yankodesign: { emoji: '🌐', label: 'Yanko Design' },
  global_open_worldlandscapearchitect: { emoji: '🌐', label: 'World Landscape Architecture' },
  global_open_architecturaldigest: { emoji: '🌐', label: 'Architectural Digest' },
  global_open_savvygardening: { emoji: '🌐', label: 'Savvy Gardening' },
  global_open_horseandhound: { emoji: '🌐', label: 'Horse & Hound' },
  global_open_eater: { emoji: '🌐', label: 'Eater' },
  global_open_bonappetit: { emoji: '🌐', label: 'Bon Appétit' },
  global_open_thekitchn: { emoji: '🌐', label: 'The Kitchn' },
  global_open_thewoksoflife: { emoji: '🌐', label: 'The Woks of Life' },
  global_open_saveur: { emoji: '🌐', label: 'Saveur' },
  global_open_wineenthusiast: { emoji: '🌐', label: 'Wine Enthusiast' },
  global_open_punchdrink: { emoji: '🌐', label: 'Punch' },
  global_open_bakeryandsnacks: { emoji: '🌐', label: 'Bakery & Snacks' },
  global_open_dairyreporter: { emoji: '🌐', label: 'DairyReporter' },
  global_open_modernfarmer: { emoji: '🌐', label: 'Modern Farmer' },
  global_open_onemileatatime: { emoji: '🌐', label: 'One Mile at a Time' },
  global_open_railjournal: { emoji: '🌐', label: 'International Railway Journal' },
  global_open_jacobin: { emoji: '🌐', label: 'Jacobin' },
  global_open_socialeurope: { emoji: '🌐', label: 'Social Europe' },
  global_open_motherjones: { emoji: '🌐', label: 'Mother Jones' },
  global_open_psypost: { emoji: '🌐', label: 'PsyPost' },
  global_open_scientificamerican: { emoji: '🌐', label: 'Scientific American' },
  global_open_phys: { emoji: '🌐', label: 'Phys.org' },
  global_open_sciencedaily: { emoji: '🌐', label: 'ScienceDaily' },
  global_open_nasa: { emoji: '🌐', label: 'NASA' },
  global_open_eff: { emoji: '🌐', label: 'EFF' },
  global_open_accessnow: { emoji: '🌐', label: 'Access Now' },
  global_open_boingboing: { emoji: '🌐', label: 'Boing Boing' },
  global_open_reasonstobecheerful: { emoji: '🌐', label: 'Reasons to be Cheerful' },
  global_open_goodnewsnetwork: { emoji: '🌐', label: 'Good News Network' },
  global_open_the74million: { emoji: '🌐', label: 'The 74' },
  global_open_scarymommy: { emoji: '🌐', label: 'Scary Mommy' },
  global_open_edweek: { emoji: '🌐', label: 'Education Week' },
  global_open_kffhealthnews: { emoji: '🌐', label: 'KFF Health News' },
  global_open_disabilityscoop: { emoji: '🌐', label: 'Disability Scoop' },
  global_open_undark: { emoji: '🌐', label: 'Undark' },
  global_open_grist: { emoji: '🌐', label: 'Grist' },
  global_open_resilience: { emoji: '🌐', label: 'Resilience' },
  global_open_thediplomat: { emoji: '🌐', label: 'The Diplomat' },
  global_open_msf: { emoji: '🌐', label: 'MSF' },
  global_open_soranews24: { emoji: '🌐', label: 'SoraNews24' },
  global_open_koreaboo: { emoji: '🌐', label: 'Koreaboo' },
  global_open_chinadevelopmentbrief: { emoji: '🌐', label: 'China Development Brief' },
  global_open_sspai: { emoji: '🌐', label: '少数派' },
  global_wired_culture: { emoji: '🌐', label: 'WIRED · Culture' },
  global_apartment: { emoji: '🌐', label: 'Apartment Therapy' },
  global_voices_digital: { emoji: '🌐', label: 'Global Voices · 数字社会' },
  global_hr_dive: { emoji: '🌐', label: 'HR Dive' },
  global_stat_health: { emoji: '🌐', label: 'STAT' },
  global_utility_dive: { emoji: '🌐', label: 'Utility Dive' },
  global_waterpower: { emoji: '🌐', label: 'Water Power' },
  global_designboom: { emoji: '🌐', label: 'designboom' },
  global_agencia_brasil: { emoji: '🌐', label: 'Agência Brasil' },
  global_orf_news: { emoji: '🌐', label: 'ORF · Nachrichten' },
  global_orf_science: { emoji: '🌐', label: 'ORF · Science' },
  global_service_public_fr: { emoji: '🌐', label: 'www.service-public.gouv.fr' },
  global_vnexpress_world: { emoji: '🌐', label: 'VnExpress · Thế giới' },
  global_antara_biz: { emoji: '🌐', label: 'ANTARA · Bisnis' },
  global_voices_it: { emoji: '🌐', label: 'Global Voices · Italiano' },
  global_pressenza_de: { emoji: '🌐', label: 'Pressenza · International DE' },
  global_voices_es: { emoji: '🌐', label: 'Global Voices · Español' },
  global_vnexpress_business: { emoji: '🌐', label: 'VnExpress · Kinh doanh' },
  global_antara_world: { emoji: '🌐', label: 'ANTARA · Internasional' },
  global_pressenza_fr: { emoji: '🌐', label: 'Pressenza · International FR' },
  global_voices_fr: { emoji: '🌐', label: 'Global Voices · Français' },
  global_pressenza_it: { emoji: '🌐', label: 'Pressenza · Internazionale' },
  asen_vnexpress_news: { emoji: '🌐', label: 'VnExpress · News' },
  asen_vnexpress_biz: { emoji: '🌐', label: 'VnExpress · Business' },
  asen_malay_mail_biz: { emoji: '🌐', label: 'Malay Mail · Money' },
  asen_businesstoday_my: { emoji: '🌐', label: 'BusinessToday MY' },
  asen_thaienquirer: { emoji: '🌐', label: 'Thai Enquirer' },
  asen_thaiger: { emoji: '🌐', label: 'The Thaiger' },
  asen_straits_asia: { emoji: '🌐', label: '海峡时报 · 亚洲' },
  global_france24: { emoji: '🌐', label: 'France 24 · FR' },
  asen_france24_en: { emoji: '🌐', label: 'France 24 · EN' },
  asen_nyt_world: { emoji: '🌐', label: '纽约时报 · 国际' },
  asen_dw_world: { emoji: '🌐', label: '德国之声 · 国际' },
  asen_npr_world: { emoji: '🌐', label: 'NPR · 国际' },
  asen_guardian_world: { emoji: '🌐', label: '卫报 · 国际' },
  global_elpais_internacional: { emoji: '🌐', label: 'El País · Internacional' },
  global_chequeado: { emoji: '🌐', label: 'Chequeado' },
  global_mongabay: { emoji: '🌐', label: 'Mongabay' },
  gind_publicnotice: { emoji: '📰', label: 'Public Notice' },
  zhm_rthk_finance: { emoji: '📰', label: '香港电台财经' },
  jiemian: { emoji: '📰', label: '界面新闻' },
  wechat_herald21: { emoji: '📰', label: '21世纪经济报道' },
  xinhua: { emoji: '📰', label: '新华' },
  sina: { emoji: '📰', label: '新浪财经' },
  sina_finance: { emoji: '📰', label: '新浪财经' },
  eastmoney: { emoji: '📊', label: '东方财富' },
  cls: { emoji: '⚡', label: '财联社' },
  wallstreetcn: { emoji: '📈', label: '华尔街见闻' },
  chinanews_finance: { emoji: '📰', label: '中新网财经' },
  cn_cas_yx: { emoji: '📰', label: '中国科学院 · 院所动态' },
  uk_gov_news: { emoji: '📰', label: '英国政府 · GOV.UK 新闻稿' },
  cn_tj_gov: { emoji: '📰', label: '天津政务网 · 部门与各区动态' },
  cn_cas_office: { emoji: '📰', label: '中国科学院 · 办公厅' },
  cn_zyshgzb: { emoji: '📰', label: '中央社会工作部' },
  cn_nea: { emoji: '📰', label: '国家能源局' },
  hk_isd_zh: { emoji: '📰', label: '香港特区政府新闻公报' },
  xueqiu: { emoji: '📈', label: '雪球' },
  reddit: { emoji: '🦍', label: 'Reddit' },
  coindesk: { emoji: '🪙', label: 'CoinDesk' },
  cointelegraph: { emoji: '🪙', label: 'Cointelegraph' },
  bloomberg: { emoji: '🏛', label: 'Bloomberg' },
  reuters: { emoji: '🏛', label: '路透' },
  marketwatch: { emoji: '📈', label: 'MarketWatch' },
  zerohedge: { emoji: '📉', label: 'ZeroHedge' },
  seekingalpha: { emoji: '🔍', label: 'Seeking Alpha' },
  ft: { emoji: '📰', label: '金融时报' },
  investing: { emoji: '💹', label: 'Investing.com' },
  decrypt: { emoji: '🪙', label: 'Decrypt' },
  federal_reserve: { emoji: '🏛', label: '美联储' },
  ecb: { emoji: '🏛', label: '欧洲央行' },
  bankofengland: { emoji: '🏛', label: '英格兰银行' },
  bbc_business: { emoji: '📺', label: 'BBC 商业' },
  arxiv_qfin: { emoji: '📐', label: 'arXiv 量化金融' },
};

const IMPORTANCE_COLOR = 'var(--color-warning-bright)';

/** Approximate "x 分钟前" / "x 小时前" formatter. UTC-safe — see ``utils/datetime``. */
function formatRelative(iso: string): string {
  return formatRelativeTz(iso);
}

/** Render a 1..5 star row. */
export function ImportanceStars({ level }: { level: ImportanceLevel | null }) {
  if (!level) return null;
  const filled = Math.max(0, Math.min(5, level));
  return (
    <Tooltip title={`重要性 ${level}/5`}>
      <span className="ad-text-small ad-text-tertiary ad-letter-spacing">
        {Array.from({ length: 5 }).map((_, i) => (
          <StarFilled
            key={i}
            className="ad-text-xs ad-mr-1"
            style={{
              color: i < filled ? IMPORTANCE_COLOR : 'var(--text-muted)',
              opacity: i < filled ? 1 : 0.4,
            }}
          />
        ))}
      </span>
    </Tooltip>
  );
}

export function formatBigNumber(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

/**
 * 标的 chip —— 全站统一点击语义：点 chip 跳 ``/instruments/:symbol``
 * 标的详情；原「点击 chip 筛选 feed」挪到 chip 旁的独立小图标按钮
 * （FilterOutlined，title="筛选该标的"）。NewsCard 与
 * NewsPreview 共用本组件，保证两端行为一致。
 *
 * 单独成组件的另一个原因：``useNavigate`` 需要 Router 上下文，而
 * NewsCard 的部分单测在无 Router 环境渲染——symbols 为空时本组件
 * 不挂载，那些用例不受影响。
 */
export function NewsSymbolChip({
  symbol,
  name,
  name_zh,
  onPickSymbol,
}: {
  symbol: string;
  name?: string | null;
  name_zh?: string | null;
  onPickSymbol: (sym: string) => void;
}) {
  const navigate = useNavigate();
  const goDetail = () =>
    navigate(`/instruments/${encodeURIComponent(symbol)}`);
  return (
    <span className="ad-news-card__chip">
      <Tag
        color="default"
        className="ad-mr-1 ad-chip-tag"
        role="link"
        tabIndex={0}
        aria-label={`查看 ${symbol} 标的详情`}
        onClick={(e) => {
          e.stopPropagation();
          goDetail();
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            e.stopPropagation();
            goDetail();
          }
        }}
      >
        <InstrumentCodeTag
          code={symbol}
          name={name ?? undefined}
          name_zh={name_zh}
        />
      </Tag>
      <Tooltip title="筛选该标的">
        <button
          type="button"
          className="ad-news-card__chip-filter"
          aria-label={`筛选 ${symbol}`}
          onClick={(e) => {
            e.stopPropagation();
            onPickSymbol(symbol);
          }}
          onKeyDown={(e) => e.stopPropagation()}
        >
          <FilterOutlined />
        </button>
      </Tooltip>
    </span>
  );
}

/** 学习中心 P2：难度标签（入门/进阶）——只在知识库语境渲染。 */
const DIFFICULTY_LABELS: Record<string, string> = {
  beginner: '入门',
  advanced: '进阶',
};

/** Single article card in the feed. */
export default function NewsCard({
  article,
  onOpen,
  disclosure,
  onPickSymbol,
  showBookmark = false,
  onToggleBookmark,
  showDifficulty = false,
}: {
  article: NewsArticle;
  onOpen: (a: NewsArticle) => void;
  disclosure?: {id:string; 'aria-expanded':boolean; 'aria-controls'?:string};
  onPickSymbol: (sym: string) => void;
  /**
   * 学习中心 P1（2026-08-02）：是否渲染收藏（稍后读）按钮。
   * 只在知识库语境传 true——/news 页不传，卡片保持原样。
   * 状态来自 ``article.bookmarked``（/learning/feed LEFT JOIN
   * user_article_state 返回），点击通过 ``onToggleBookmark`` 上抛，
   * 由父组件调 API + 乐观更新（卡片自身不持有 API client）。
   */
  showBookmark?: boolean;
  onToggleBookmark?: (a: NewsArticle) => void;
  /**
   * 学习中心 P2（2026-08-02）：是否渲染难度标签（入门/进阶）。
   * 数据来自 ``article.difficulty_default``（源级打标，/learning
   * 端点 JOIN news_source_meta 返回）；null 时不渲染。与
   * showBookmark 同模式——/news 页不传，默认零变化。
   */
  showDifficulty?: boolean;
}) {
  // Fallback for unmapped sources shows the raw key only — the
  // sourceOptions dropdown label carries a "(count)" suffix that must
  // never leak into the card meta row.
  const source = SOURCE_LABELS[article.source] ?? {
    emoji: '🔗',
    label: article.source,
  };
  const market = MARKET_BADGE[article.market];
  const lead = leadOnly(article);
  const sentiment = !lead && article.sentiment_label;
  // 收藏/已读布尔只在 /learning 端点里返回（/news 没有这两个字段），
  // 缺省视为 false。
  const bookmarked = article.bookmarked ?? false;
  const isRead = article.read ?? false;
  // 难度标签：仅 showDifficulty 且源已打标（beginner/advanced）时渲染。
  const difficulty =
    showDifficulty && article.difficulty_default
      ? article.difficulty_default
      : null;
  // 互动数据是纯静态统计（入库时抓取的社交计数，不可交互），用纯
  // 文字「1.2k 赞 · 340 评」呈现，去掉图标按钮感。
  const engagement = article.engagement;
  const engagementParts: string[] = [];
  if (engagement?.likes != null)
    engagementParts.push(`${formatBigNumber(engagement.likes)} 赞`);
  if (engagement?.comments != null)
    engagementParts.push(`${formatBigNumber(engagement.comments)} 评`);
  if (engagement?.shares != null)
    engagementParts.push(`${formatBigNumber(engagement.shares)} 转`);
  if (engagement?.views != null)
    engagementParts.push(`${formatBigNumber(engagement.views)} 阅`);

  return (
    // Custom button: a semantic ``<article>`` cannot carry
    // ``role="button"`` (jsx-a11y error), so the card is a plain div
    // with the full button contract (role + tabIndex + Enter/Space).
    <div
      className="ad-news-card"
      {...disclosure}
      role="button"
      tabIndex={0}
      aria-label={article.title_zh ?? article.title}
      onClick={() => onOpen(article)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ' || (e.key === 'Escape' && disclosure?.['aria-expanded'])) {
          e.preventDefault();
          onOpen(article);
        }
      }}
    >
      {/* Row 1: source · market · time · importance */}
      <div className="ad-news-card__meta">
        <span>{source.emoji} {source.label}</span>
        <span className="ad-text-muted">·</span>
        {market && <ThemeTag variant={market.variant} className="ad-detail-tag">{market.label}</ThemeTag>}
        <EventCategoryTag value={article.event_category} />
        {/* 难度标签（P2）——入门绿 / 进阶橙，颜色走 theme.css token
            （NewsCard.css .ad-news-card__difficulty--*）。 */}
        {difficulty && (
          <span
            className={`ad-news-card__difficulty ad-news-card__difficulty--${difficulty}`}
          >
            {DIFFICULTY_LABELS[difficulty] ?? difficulty}
          </span>
        )}
        <span className="ad-flex-1" />
        <Tooltip title={formatDateTimeSeconds(article.published_at)}>
          <span>{formatRelative(article.published_at)}</span>
        </Tooltip>
        {article.evidence_status === 'flash' && <span>快讯</span>}
        {lead ? <span>仅线索 · {leadReason(article)}</span> : <ImportanceStars level={article.importance} />}
        {/* 收藏（稍后读）按钮——只在知识库语境渲染（showBookmark）。
            已收藏用实心高亮；点击 stopPropagation 避免触发卡片打开。 */}
        {showBookmark && (
          <Tooltip title={bookmarked ? '取消收藏' : '收藏（稍后读）'}>
            <button
              type="button"
              className={`ad-news-card__bookmark ${bookmarked ? 'ad-news-card__bookmark--active' : ''}`}
              aria-label={bookmarked ? '取消收藏' : '收藏（稍后读）'}
              aria-pressed={bookmarked}
              onClick={(e) => {
                e.stopPropagation();
                onToggleBookmark?.(article);
              }}
              onKeyDown={(e) => e.stopPropagation()}
            >
              {bookmarked ? <BookFilled /> : <BookOutlined />}
            </button>
          </Tooltip>
        )}
      </div>

      {/* Title — Chinese-first: the ingestion pipeline auto-translates
          non-Chinese articles into ``title_zh``; when present we render
          it with a small 「译」 badge and keep the original title one
          hover away (Tooltip). 已读文章（/learning feed 的 read 布尔）
          标题降透明度，视觉上退到背景层。 */}
      <div
        className={`ad-news-card__title ${isRead ? 'ad-news-card__title--read' : ''}`}
      >
        {article.title_zh ?? article.title}
        {article.title_zh && (
          <Tooltip title={`原标题：${article.title}`}>
            <span className="ad-news-card__translated-badge">译</span>
          </Tooltip>
        )}
      </div>

      {/* AI one-sentence Chinese digest (方向 D) — rendered on mobile
          AND desktop (the body preview drops out on mobile, but this
          line stays: it is the feed's main scanning aid). Renders
          nothing when the drain job hasn't summarized the row yet. */}
      {!lead && article.summary_zh && (
        <div className="ad-news-card__ai-summary">{article.summary_zh}</div>
      )}

      {/* Body preview */}
      {article.body && (
        <div className="ad-news-card__body">
          {article.body}
        </div>
      )}

      {/* Row 3: symbols + sentiment + engagement */}
      <div className="ad-news-card__footer">
        <Space size={8} wrap>
          {article.symbols.slice(0, 6).map((s) => (
            <NewsSymbolChip
              key={`${s.symbol}-${s.match_type}`}
              symbol={s.symbol}
              name={s.name}
              name_zh={s.name_zh}
              onPickSymbol={onPickSymbol}
            />
          ))}
        </Space>

        <span className="ad-flex-1" />

        {sentiment && (
          <Tooltip
            title={
              article.sentiment_score != null
                ? // N2（2026-08-03）：分数走统一归一化（-100..100 与
                  // -1..1 双标度），与 detail 页 / 抽屉同源。
                  `分数 ${formatSentimentScore(article.sentiment_score)} · 置信度 ${(
                    (article.sentiment_confidence ?? 0) * 100
                  ).toFixed(0)}%`
                : SENTIMENT_LABELS[sentiment]
            }
          >
            <Badge
              color={SENTIMENT_COLORS[sentiment]}
              text={
                <span
                  className="ad-sentiment-label"
                  style={{ color: SENTIMENT_COLORS[sentiment] }}
                >
                  {SENTIMENT_LABELS[sentiment]}
                </span>
              }
            />
          </Tooltip>
        )}

        {engagementParts.length > 0 && (
          <span className="ad-news-card__engagement">
            {engagementParts.join(' · ')}
          </span>
        )}
        <Tooltip title="查看原文">
          <a
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            className="ad-news-card__link"
            aria-label={`原文链接: ${article.title}`}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => e.stopPropagation()}
          >
            <LinkOutlined />
          </a>
        </Tooltip>
      </div>
    </div>
  );
}
