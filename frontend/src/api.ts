export const base=(import.meta.env.VITE_API_URL || 'http://127.0.0.1:8010/api').replace(/\/$/,'')
export interface Item {dish_id:string;name:string;quantity:number;unit_price:number}
export interface Cart {items:Item[];total:number;eta_minutes:number;restaurant:string|null}
export interface Profile {city:string;diet:string;budget:number;allergens:string[];address:string|null;latitude:number;longitude:number;estimated:boolean}
export interface Order {order_id:string;total:number;status:string;created_at?:string;items?:Item[];history?:{status:string;at:string}[]}
export interface ChatEvent {type:string;data:{text?:string;tool?:string;outcome?:string;elapsed_ms?:number;preview_id?:string;items?:Item[];total?:number;restaurant?:string;eta_minutes?:number;detail?:string;code?:string}}
export interface Turn {request_id:string;user:string;assistant:string;status:string;events:ChatEvent[]}
export interface Conversation {id:string;phase:string}
export interface WeatherSnapshot {temperature_c:number;condition:string;condition_label:string;weather_code:number;precipitation_mm:number;source:string;observed_at:string|null}
export interface DishSuggestion {dish_id:string;dish_name:string;restaurant_id:string;restaurant_name:string;cuisine:string;price:number;eta_minutes:number;rating:number;spice_level:number;reason:string;prompt:string}
export interface SuggestionsResponse {city:string;slot:string;slot_label:string;ist_time:string;weather_available:boolean;weather:WeatherSnapshot|null;headline:string;attribution:string|null;suggestions:DishSuggestion[]}
export async function request(path:string,method='GET',body?:unknown,signal?:AbortSignal){
 const token=sessionStorage.getItem('twiggy.session')
 const res=await fetch(base+path,{method,signal,cache:'no-store',headers:{...(token?{Authorization:'Bearer '+token}:{}),...(body?{'Content-Type':'application/json'}:{})},body:body?JSON.stringify(body):undefined})
 if(!res.ok){if(res.status===401 && token && token===sessionStorage.getItem('twiggy.session'))window.dispatchEvent(new Event('genie:expired'))
 const e=await res.json().catch(()=>({}));throw new Error(typeof e.detail==='string'?e.detail:e.code || 'Request failed ('+res.status+')')}
 return res
}
export async function api<T>(path:string,method='GET',body?:unknown,signal?:AbortSignal):Promise<T>{return (await request(path,method,body,signal)).json()}
export async function chatStream(id:string,body:object,signal:AbortSignal,onEvent:(e:ChatEvent)=>void){
 const res=await request('/conversations/'+id+'/messages','POST',body,signal)
 const reader=res.body!.pipeThrough(new TextDecoderStream()).getReader()
 let buffer='',done=false
 try{while(true){const chunk=await reader.read();if(chunk.done)break;buffer+=chunk.value;let end
 while((end=/\r?\n\r?\n/.exec(buffer))){const block=buffer.slice(0,end.index);buffer=buffer.slice(end.index+end[0].length)
 const lines=block.split(/\r?\n/),type=lines.find(x=>x.startsWith('event:'))?.slice(6).trim()
 if(type){onEvent({type,data:JSON.parse(lines.filter(x=>x.startsWith('data:')).map(x=>x.slice(5)).join('\n'))});if(type==='done')done=true}}}
 if(!done)throw new Error('Connection interrupted. Refresh the conversation before sending again.')
 }finally{reader.releaseLock()}
}
export const money=(n:number)=>'₹'+n.toLocaleString('en-IN')
export const label=(s:string)=>s.toLowerCase().replaceAll('_',' ')
