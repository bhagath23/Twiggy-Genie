import {useEffect,useRef,useState,type FormEvent} from 'react'
import {ArrowRight, CookingPot, MapPin} from 'lucide-react'
import {DishArt} from './DishArt'
import {api,type Profile} from './api'
export function Brand(){return <div className="brand"><span className="brandmark"><CookingPot size={23}/></span>Twiggy <i>Genie</i></div>}
export function Auth({enter,notice}:{enter:()=>void;notice:string}){
 const [register,set]=useState(false),[busy,loading]=useState(false),[error,fail]=useState('')
 const [slow,setSlow]=useState(false)
 const pending=useRef(false)
 useEffect(()=>{
   if(!busy)return
   const timer=window.setTimeout(()=>setSlow(true),5000)
   return ()=>window.clearTimeout(timer)
 },[busy])
 async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();if(pending.current)return;pending.current=true;loading(true);fail('')
 const values=Object.fromEntries(new FormData(e.currentTarget));try{const r=await api<{token:string}>('/auth/'+(register?'register':'login'),'POST',values);sessionStorage.setItem('twiggy.session',r.token);enter()}catch(e){fail(String((e as Error).message))}finally{pending.current=false;loading(false);setSlow(false)}}
 return <main className="auth"><div className="poster"><Brand/><div><div className="bowl" aria-hidden="true"><DishArt/></div><h1>Your table<br/>is <em>ready.</em></h1><p>Find a meal, build your cart and follow your simulated delivery.</p></div><span className="posterfoot">TWIGGY GENIE &nbsp; / &nbsp; FOOD ORDERING</span></div><section className="sign"><Brand/><h2>{register?'Create your account':'Welcome back'}</h2><p>{register?'Set up your personal ordering space.':'Sign in to your conversations and cart.'}</p><form onSubmit={submit}><label>Email address<input name="email" type="email" autoComplete="email" required/></label><label>Password<input name="password" type="password" autoComplete={register?'new-password':'current-password'} minLength={register?12:1} required/></label>{register&&<small>Use at least 12 characters.</small>}{(error||notice)&&<p role="alert">{error||notice}</p>}<button className="primary" disabled={busy}>{busy?'Please wait…':register?'Create account':'Sign in'} <ArrowRight size={17}/></button>{busy&&slow&&<small role="status">The server may be starting up. This can take around a minute. Please wait.</small>}</form><button disabled={busy} className="link" onClick={()=>{set(!register);fail('')}}>{register?'Already registered? Sign in':'New to Twiggy? Create an account'}</button></section></main>
}
export function ProfileForm({p,saved}:{p:Profile;saved:(p:Profile)=>void}){
 const [msg,set]=useState(''),[busy,wait]=useState(false)
 async function submit(e:FormEvent<HTMLFormElement>){e.preventDefault();const f=new FormData(e.currentTarget);wait(true)
 try{const body:Record<string,unknown>={city:f.get('city'),diet:f.get('diet'),budget:Number(f.get('budget')),address:f.get('address')||null,allergens:f.getAll('allergens')}
 if(f.get('latitude')||f.get('longitude')){if(!f.get('latitude')||!f.get('longitude'))throw Error('Enter both coordinates.');body.latitude=Number(f.get('latitude'));body.longitude=Number(f.get('longitude'))}
 saved(await api<Profile>('/profile','PATCH',body));set('Profile saved.')}catch(e){set((e as Error).message)}finally{wait(false)}}
 return <form className="sheet profile" onSubmit={submit}><MapPin className="accent"/><h1>Your profile</h1><p>Delivery details and dietary preferences</p><div className="formgrid"><label>City<select name="city" defaultValue={p.city}>{['Bengaluru','Mumbai','Delhi','Hyderabad','Chennai','Pune'].map(x=><option key={x}>{x}</option>)}</select></label><label>Diet<select name="diet" defaultValue={p.diet}>{['veg','jain','eggetarian','nonveg'].map(x=><option key={x}>{x}</option>)}</select></label></div><label>Default budget (INR)<input type="number" name="budget" defaultValue={p.budget} min="1" required/></label><label>Delivery address<input name="address" defaultValue={p.address||''}/></label><small>{p.estimated?'ETA uses estimated city coordinates.':'ETA uses your provided coordinates.'}</small><div className="formgrid">{(['latitude','longitude'] as const).map(k=><label key={k}>{k}<input type="number" step="any" name={k} defaultValue={p.estimated?'':p[k]} /></label>)}</div><fieldset><legend>Exclude allergens</legend><div className="checks">{['dairy','egg','gluten','peanut','shellfish','soy','tree_nut'].map(x=><label key={x}><input type="checkbox" name="allergens" value={x} defaultChecked={p.allergens.includes(x)}/>{x.replace('_',' ')}</label>)}</div></fieldset><button className="primary" disabled={busy}>Save profile</button><span role="status">{msg}</span></form>
}

