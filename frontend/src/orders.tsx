import {useEffect,useState} from 'react'
import {ReceiptText,ChevronRight} from 'lucide-react'
import {api,label,money,type Order} from './api'
export function Orders(){
 const [rows,set]=useState<Order[]>(),[detail,show]=useState<Order>(),[id,pick]=useState(''),[error,fail]=useState(''),[busy,wait]=useState(false),[count,reload]=useState(0)
 useEffect(()=>{const ac=new AbortController();let fetching=false
 async function load(){if(fetching)return;fetching=true;try{const r=await api<Order[]>('/orders','GET',undefined,ac.signal);set(r);if(id)show(await api<Order>('/orders/'+id,'GET',undefined,ac.signal));fail('')}catch(e){if(!ac.signal.aborted)fail((e as Error).message)}finally{fetching=false}}
 void load();const t=setInterval(load,8000);return()=>{ac.abort();clearInterval(t)}},[id,count])
 async function cancel(){wait(true);try{show(await api<Order>('/orders/'+id+'/cancel','POST'));reload(n=>n+1)}catch(e){fail((e as Error).message)}finally{wait(false)}}
 return <section className="sheet"><ReceiptText className="accent"/><h1>Your orders</h1><p>Simulated orders and delivery tracking</p>{error&&<p role="alert">{error}</p>}{!rows?'Loading orders…':!rows.length?<p className="empty">Your orders will appear here after checkout.</p>:rows.map(o=><button key={o.order_id} className="orderrow" onClick={()=>{show(undefined);pick(o.order_id);reload(n=>n+1)}}><span>Order {o.order_id.slice(0,8)}<small>{new Date(o.created_at!).toLocaleString()}</small></span><b>{money(o.total)}</b><span className="status">{label(o.status)}</span><ChevronRight size={16}/></button>)}{detail&&<div className="tracking"><h2>Order tracking</h2><small>{detail.order_id}</small>{detail.items?.map(i=><p key={i.dish_id}>{i.quantity} × {i.name} · {money(i.unit_price)} each</p>)}<ol>{detail.history?.map(h=><li key={h.status}><strong>{label(h.status)}</strong> · {new Date(h.at).toLocaleTimeString()}</li>)}</ol>{['PLACED','ACCEPTED'].includes(detail.status)&&<button className="outline" disabled={busy} onClick={cancel}>Cancel simulated order</button>}</div>}</section>
}
