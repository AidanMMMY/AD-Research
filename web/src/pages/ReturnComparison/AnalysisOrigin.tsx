import { Link, useSearchParams } from 'react-router-dom';
import { useAuthStore } from '@/stores/auth';
import { analysisCodes } from '@/hooks/useAnalysisCodes';
import { listVisit, validOrigin } from '@/utils/analysisJourney';
import { useEdition } from '@/pages/DiscoveryEditions/archive';
import '@/components/workflow/workflow.css';

function EditionOrigin({market,week,codes}:{market:string;week:string;codes:string[]}) {
  const {data,isPending,isError} = useEdition(market,week);
  const issue = data?.edition?.week === week ? data.edition : null;
  const listed = new Set(issue?.stories.flatMap(story=>story.items.map(item=>item.code)));
  const picked = codes.filter(code=>listed.has(code));
  const back = new URLSearchParams({market,week});
  if (picked.length) back.set('picked',picked.slice(0,10).join(','));
  return <div className="rf-links">
    <Link to={'/discovery-editions?'+back}>← 返回{market==='US'?'美股':'A 股'}专题 · {week} 当周</Link>
    {isPending ? <span>核对存档中…</span>
      : isError || !issue || issue.reason || !issue.dates.length ? <span>未能核实该期样本。</span>
      : <span>当期复权收盘价 · {issue.dates[0]} 至 {issue.dates[issue.dates.length-1]} · {issue.dates.length} 个交易日 ·
        可比 {issue.eligible}/{issue.universe} 只 · 清单中 {picked.length}/{codes.length} 只见于本期两栏</span>}
    <span>下方按当前可用数据另算，不复现历史专题。</span>
  </div>;
}

export default function AnalysisOrigin() {
  const [params] = useSearchParams();
  const owner = useAuthStore(s=>[s.user?.id,s.session].join('/'));
  const via = validOrigin(params.get('via'));
  if (!via) return null;
  const [kind,market,week] = via.split('.');
  if (kind === 'edition') return <EditionOrigin market={market==='US'?'US':'A股'}
    week={week} codes={analysisCodes(params.get('codes'))} />;
  const visit = listVisit(owner,via);
  const scores = kind === 'scores';
  return <div className="rf-links">
    <Link to={{pathname:scores?'/scores':'/screen',search:visit?.search}}
      state={visit ? {analysisReturn:via} : undefined}>← 返回{scores?'评分排名':'条件筛选'}</Link>
    <span>{visit ? '对比清单可跨页保留，分析区间独立于原榜单。' : '原页面条件未保留。'}</span>
  </div>;
}
