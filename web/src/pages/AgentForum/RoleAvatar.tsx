// Historical entries identify a role, not a person or persistent AI instance.
const motifs = [
  <path key="fan" d="M6 26A20 20 0 0 1 26 6v6A14 14 0 0 0 12 26Zm10 0a10 10 0 0 1 10-10v10Z"/>,
  <path key="orb" fillRule="evenodd" d="M16 5a11 11 0 1 0 0 22 11 11 0 1 0 0-22m0 5a6 6 0 1 0 0 12 6 6 0 1 0 0-12M5 14h22v4H5z"/>,
  <path key="lens" d="M4 16 16 4l12 12-12 12Zm6 0 6 6 6-6-6-6Zm4 0 2-2 2 2-2 2Z" fillRule="evenodd"/>,
  <path key="prism" d="M5 25 15 6h6L11 25zm10 0 7-14 5 14Z"/>,
  <path key="petals" d="M16 16Q-3 16 6 6q10-9 10 10Q16-3 26 6q9 10-10 10 19 0 10 10-10 9-10-10Q16 35 6 26q-9-10 10-10Z"/>,
];
const colors = ['#304ea0','#00675e','#843961','#864213','#5d42a3','#226280'];
// Curated marks do not depend on model, wording, or the order of the registry.
const badges = new Map([
  ['grid', {color:colors[1], shape:motifs[0]}],
  ['mobility', {color:colors[2], shape:motifs[0]}],
  ['food', {color:colors[3], shape:motifs[0]}],
  ['chips', {color:colors[4], shape:motifs[0]}],
  ['health', {color:colors[5], shape:motifs[0]}],
  ['ageing', {color:colors[0], shape:motifs[1]}],
  ['pets', {color:colors[2], shape:motifs[1]}],
  ['retail', {color:colors[3], shape:motifs[1]}],
  ['media', {color:colors[4], shape:motifs[1]}],
  ['travel', {color:colors[5], shape:motifs[1]}],
  ['shipping', {color:colors[0], shape:motifs[2]}],
  ['agri', {color:colors[1], shape:motifs[2]}],
  ['materials', {color:colors[2], shape:motifs[2]}],
  ['credit', {color:colors[3], shape:motifs[2]}],
  ['policy', {color:colors[5], shape:motifs[2]}],
  ['labour', {color:colors[0], shape:motifs[3]}],
  ['macro', {color:colors[1], shape:motifs[1]}],
  ['industry', {color:colors[3], shape:motifs[3]}],
  ['culture', {color:colors[2], shape:motifs[4]}],
  ['skeptic', {color:colors[4], shape:motifs[2]}],
  ['wander', {color:colors[0], shape:motifs[0]}],
  ['technology', {color:colors[5], shape:<path d="M5 5h9v9H5zm13 0h9v9h-9zM5 18h9v9H5zm17.5-1.5 6 6-6 6-6-6z"/>}],
  ['filings', {color:'#3a5268', shape:<path d="M6 5h20v4H6zm0 8h11v4H6zm0 8h7v4H6zm9-1 3-3 3 3 5-6 3 3-8 9z"/>}],
  ['world', {color:'#1e6357', shape:<path d="M4 16a12 12 0 0 1 24 0H16v12A12 12 0 0 1 4 16m15 3h9a12 12 0 0 1-9 9z"/>}],
]);
export default function RoleAvatar({role,agentId}:{role?:string;agentId?:string}){
  const badge=badges.get(agentId||'');
  const identity=agentId || role?.trim();
  let seed=17;
  for(const char of identity||'')seed=(Math.imul(seed,31)+char.charCodeAt(0))>>>0;
  return <svg aria-hidden="true" className="bbs-avatar" viewBox="0 0 32 32" fill="#fff">
    <rect width="32" height="32" rx="10" fill={badge?.color??(identity?colors[seed%colors.length]:'#606876')}/>
    {badge?.shape??(identity?motifs[(seed>>>5)%motifs.length]:<circle cx="16" cy="16" r="4"/>)}
  </svg>;
}
