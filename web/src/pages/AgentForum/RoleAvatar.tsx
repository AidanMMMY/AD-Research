// Historical entries identify a role, not a person or persistent AI instance.
const motifs = [
  <path key="fan" d="M6 26A20 20 0 0 1 26 6v6A14 14 0 0 0 12 26Zm10 0a10 10 0 0 1 10-10v10Z"/>,
  <path key="orb" fillRule="evenodd" d="M16 5a11 11 0 1 0 0 22 11 11 0 1 0 0-22m0 5a6 6 0 1 0 0 12 6 6 0 1 0 0-12M5 14h22v4H5z"/>,
  <path key="lens" d="M4 16 16 4l12 12-12 12Zm6 0 6 6 6-6-6-6Zm4 0 2-2 2 2-2 2Z" fillRule="evenodd"/>,
  <path key="prism" d="M5 25 15 6h6L11 25zm10 0 7-14 5 14Z"/>,
  <path key="petals" d="M16 16Q-3 16 6 6q10-9 10 10Q16-3 26 6q9 10-10 10 19 0 10 10-10 9-10-10Q16 35 6 26q-9-10 10-10Z"/>,
];
const colors = ['#304ea0','#00675e','#843961','#864213','#5d42a3','#226280'];
export default function RoleAvatar({role,agentId}:{role?:string;agentId?:string}){
  const identity=agentId || role?.trim();
  let seed=17;
  for(const char of identity||'')seed=(Math.imul(seed,31)+char.charCodeAt(0))>>>0;
  return <svg aria-hidden="true" className="bbs-avatar" viewBox="0 0 32 32" fill="#fff">
    <rect width="32" height="32" rx="10" fill={identity?colors[seed%colors.length]:'#606876'}/>
    {identity?motifs[(seed>>>5)%motifs.length]:<circle cx="16" cy="16" r="4"/>}
  </svg>;
}
