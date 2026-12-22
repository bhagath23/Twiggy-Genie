import {useEffect,useRef,useState} from 'react'
import {createRoot} from 'react-dom/client'
import {ArrowUp,ChefHat,ChevronDown,Clock3,Leaf,LogOut,MapPin,Menu,MessageSquare,Plus,Receipt,ShoppingBag,Sparkles,Square,UserRound,X} from 'lucide-react'
import {Auth,Brand,ProfileForm} from './account'
import {DishArt} from './DishArt'
import {Orders} from './orders'
import {api,chatStream,label,money,type Cart,type Conversation,type Profile,type Turn,type ChatEvent} from './api'
import './style.css'

function App(){
 const [signed,set]=useState(!!sessionStorage.getItem('twiggy.session')),[notice,note]=useState('')
 const logout=(reason='')=>{sessionStorage.removeItem('twiggy.session');set(false);note(reason)}
 useEffect(()=>{const expired=()=>logout('Your session expired. Sign in again.');window.addEventListener('genie:expired',expired);return()=>window.removeEventListener('genie:expired',expired)},[])
 return signed?<Workspace logout={()=>logout()}/>:<Auth notice={notice} enter={()=>{set(true);note('')}}/>
}
function Workspace({logout}:{logout:()=>void}){
 const [page,nav]=useState('Chat'),[mobile,toggle]=useState(false),[convos,cs]=useState<Conversation[]>([]),[cid,choose]=useState(''),[turns,history]=useState<Turn[]>([]),[cart,basket]=useState<Cart>(),[profile,pref]=useState<Profile>(),[input,type]=useState(''),[busy,wait]=useState(false),[loading,load]=useState(true),[error,fail]=useState(''),[revision,refresh]=useState(0)
 const stream=useRef<AbortController|null>(null),locked=useRef(false),bottom=useRef<HTMLDivElement>(null)
 useEffect(()=>()=>{stream.current?.abort()},[])
 useEffect(()=>{const a=new AbortController();load(true)
 Promise.all([api<Conversation[]>('/conversations','GET',undefined,a.signal),api<Cart>('/cart','GET',undefined,a.signal),api<Profile>('/profile','GET',undefined,a.signal)]).then(async([c,k,p])=>{const id=cid||c[0]?.id||'';const t=id?await api<Turn[]>('/conversations/'+id+'/messages','GET',undefined,a.signal):[];if(a.signal.aborted)return;cs(c);basket(k);pref(p);history(t);choose(id)}).catch(e=>{if(!a.signal.aborted)fail(e.message)}).finally(()=>{if(!a.signal.aborted)load(false)});return()=>a.abort()},[cid,revision])
 const running=turns.some(t=>t.status==='running')
 useEffect(()=>{if(running&&!busy){const t=setTimeout(()=>refresh(n=>n+1),1800);return()=>clearTimeout(t)}},[running,busy,revision])
 useEffect(()=>{bottom.current?.scrollIntoView({block:'nearest'})},[turns])
 async function fresh(){if(locked.current)return;locked.current=true;wait(true);try{const c=await api<{id:string}>('/conversations','POST');history([]);choose(c.id);nav('Chat');toggle(false);fail('')}catch(e){fail((e as Error).message)}finally{locked.current=false;wait(false)}}
 async function send(text:string,preview?:string){
 if(locked.current||loading||running||(!text.trim()&&!preview))return
 locked.current=true;wait(true);fail('');type('');const ac=new AbortController();stream.current=ac
 const request_id=crypto.randomUUID();let id=cid
 try{if(!id){id=(await api<{id:string}>('/conversations','POST')).id;choose(id)}
 history(ts=>[...ts,{request_id,user:text||'Confirm preview',assistant:'',events:[],status:'streaming'}])
 await chatStream(id,{request_id,text,...(preview?{preview_id:preview}:{})},ac.signal,e=>{
 history(ts=>{const prior=ts.find(t=>t.request_id===request_id)||{request_id,user:text||'Confirm preview',assistant:'',events:[],status:'streaming'};return [...ts.filter(t=>t.request_id!==request_id),{...prior,assistant:prior.assistant+(e.type==='message_delta'?e.data.text||'':''),events:[...prior.events,e]}]})
 if(e.type==='cart_updated')basket(c=>({...c,items:e.data.items||[],total:e.data.total||0,eta_minutes:c?.eta_minutes||0,restaurant:c?.restaurant||null}))
 })}catch(e){fail(ac.signal.aborted?'Stream stopped. Checking the saved conversation…':(e as Error).message)}finally{stream.current=null;locked.current=false;wait(false);load(true);refresh(n=>n+1)}}
 const phase=convos.find(c=>c.id===cid)?.phase
 const lastPreview=turns.flatMap(t=>t.events).filter(e=>e.type==='confirmation_required').at(-1)
 const pending=turns.flatMap(t=>t.events).filter(e=>e.type===(phase==='awaiting_confirmation'?'confirmation_required':'additional_approval_required')).at(-1)
 const showApproval=!!pending&&!!phase&&phase!=='normal'&&!loading&&!busy&&!running
 const disabled=busy||loading||running
 function to(p:string){nav(p);toggle(false);fail('')}
 return <div className="shell"><header className="mast"><button className="hamb" aria-label="Conversations" onClick={()=>toggle(!mobile)}><Menu/></button><Brand/><div className="nav">{[['Chat',MessageSquare],['Orders',Receipt],['Profile',UserRound]].map(([p,Icon])=>{const I=Icon as typeof Receipt;return <button key={String(p)} className={page===p?'active':''} onClick={()=>to(String(p))}><I size={16}/>{String(p)}</button>})}</div><button className="signout" onClick={logout} aria-label="Sign out"><LogOut size={17}/></button></header>
 <div className="layout"><aside className={'rail '+(mobile?'visible':'')}><div className="railtop"><h2>Conversations</h2><button aria-label="Close sidebar" className="hamb" onClick={()=>toggle(false)}><X/></button></div><button className="primary new" disabled={disabled} onClick={fresh}><Plus size={17}/> New conversation</button><small className="eyebrow">CHAT HISTORY</small><div className="threads">{convos.map((c,i)=><button className={c.id===cid?'current':''} key={c.id} disabled={busy} onClick={()=>{load(c.id!==cid);choose(c.id);to('Chat')}}><MessageSquare size={15}/><span>Conversation {convos.length-i}</span></button>)}{!convos.length&&<small>No conversations yet.</small>}</div><div className="railfoot"><Leaf size={17}/><span>{profile?.diet||'Your'} preferences<small>{profile?.city||'Loading profile…'}</small></span></div></aside>
 <main className="work">{error&&<div className="alert" role="alert">{error}<button onClick={()=>{fail('');refresh(n=>n+1)}}>Refresh</button></div>}
 {page==='Profile'?profile?<ProfileForm p={profile} saved={p=>{pref(p);refresh(n=>n+1)}}/>:'Loading profile…':page==='Orders'?<Orders/>:<><div className="topline"><div><small className="eyebrow block mb-1">ORDERING ASSISTANT</small><h1>Genie kitchen<span>.</span></h1></div><span className="city"><MapPin size={15}/>{profile?.city||'Loading…'}</span></div>
 <div className="columns"><section className="chat"><div className="chathead"><span className="avatar"><ChefHat size={22}/></span><div><b>Genie</b><small>AI food assistant</small></div></div><div className="messages" aria-live="polite">{!turns.length?<div className="welcome"><div className="foodart" aria-hidden="true"><DishArt/></div><h2>What sounds good?</h2><p>Tell me your cravings, budget or dietary preferences.</p><div className="suggest">{['Find a vegetarian lunch','Show my cart'].map(x=><button key={x} disabled={disabled} onClick={()=>send(x)}>{x} ↗</button>)}</div></div>:turns.map(t=><article key={t.request_id}><div className="bubble user">{t.user||'Confirm preview'}</div><Trace events={t.events}/>{t.assistant?<div className="bubble reply"><Sparkles size={15}/><span>{t.assistant}</span></div>:<small>Genie is working…</small>}{t.events.filter(e=>e.type==='error').map((e,i)=><small role="alert" key={i}>{label(e.data.detail||e.data.code||'Request failed')}</small>)}</article>)}<div ref={bottom}/></div>
 {showApproval&&<div className="approve"><b>{phase==='awaiting_confirmation'?'Review your simulated order':'Additional budget approval'}</b><p>{lastPreview?.data.restaurant} · {money(lastPreview?.data.total||0)} · {lastPreview?.data.eta_minutes} min</p><button className="primary" onClick={()=>send('',pending.data.preview_id)}>{phase==='awaiting_confirmation'?'Confirm order':'Approve additional amount'}</button> <button className="outline" onClick={()=>send('no')}>Reject</button></div>}
 <form className="compose" onSubmit={e=>{e.preventDefault();void send(input)}}><input aria-label="Message Genie" placeholder="Ask Genie about your next meal…" value={input} onChange={e=>type(e.target.value)} maxLength={2000}/>{busy?<button type="button" aria-label="Stop stream" onClick={()=>stream.current?.abort()}><Square size={16}/></button>:<button disabled={disabled||!input.trim()} aria-label="Send message"><ArrowUp size={19}/></button>}</form></section>
 <aside className="cart"><div className="carttitle"><ShoppingBag size={20}/><h2>Your cart</h2><span>{cart?.items.reduce((n,i)=>n+i.quantity,0)||0}</span></div>{!cart?<p>Loading cart…</p>:!cart.items.length?<div className="emptycart"><ShoppingBag size={35}/><h3>Your bag is empty</h3><p>Items you add with Genie will appear here.</p></div>:<><strong>{cart.restaurant}</strong>{cart.items.map(i=><div className="line" key={i.dish_id}><div>{i.name}<small>{i.quantity} × {money(i.unit_price)}</small></div><b>{money(i.quantity*i.unit_price)}</b></div>)}<div className="line"><b>Total</b><b>{money(cart.total)}</b></div><p className="inline"><Clock3 size={15}/> Estimated {cart.eta_minutes} min</p><button className="outline" disabled={disabled} onClick={()=>send('Preview my cart')}>Preview cart</button></>}<div className="sim"><span/> Simulated ordering & delivery</div></aside></div></>}</main></div></div>
}
function Trace({events}:{events:ChatEvent[]}){const calls=events.filter(e=>e.type==='tool_started'),completed=events.filter(e=>e.type==='tool_completed');return calls.length?<details><summary><Sparkles size={13}/> Kitchen activity · {calls.length} <ChevronDown size={13}/></summary>{calls.map((e,i)=><div key={i}>{label(e.data.tool||'tool')} <small>{completed[i]?.data.outcome||'working…'}</small></div>)}</details>:null}
createRoot(document.getElementById('root')!).render(<App/>)

