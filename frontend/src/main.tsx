import React,{useState,useEffect} from "react";
import {createRoot} from "react-dom/client";
import "./style.css";
const roles={admin:"Administrador",supervisor:"Supervisor",technician:"Técnico",finance:"Financeiro"};
type User={id:number,name:string,email:string,role:keyof typeof roles,company?:string};
function App(){
 const [token,T]=useState(""),[me,M]=useState<User|null>(null),[users,U]=useState<User[]>([]),[error,E]=useState(""),[page,P]=useState("Painel");
 async function api(path:string,body?:object,method="POST",auth=token){
  const r=await fetch("/api/"+path,{method:body?method:"GET",headers:{"Content-Type":"application/json",Authorization:"Bearer "+auth},body:body?JSON.stringify(body):undefined});
  const d=await r.json();if(!r.ok)throw Error(typeof d.detail==="string"?d.detail:"Dados inválidos");return d;
 }
 async function login(e:React.FormEvent<HTMLFormElement>){e.preventDefault();E("");try{const d=await api("login",Object.fromEntries(new FormData(e.currentTarget)));const u=await api("me",undefined,"GET",d.token);T(d.token);M(u);}catch(e){E(String(e))}}
 async function load(){try{U(await api("users"));}catch(e){E(String(e))}}
 useEffect(()=>{if(page==="Usuários"&&me?.role==="admin")load()},[page,me]);
 async function add(e:React.FormEvent<HTMLFormElement>){e.preventDefault();const form=e.currentTarget;try{await api("users",Object.fromEntries(new FormData(form)));form.reset();E("");await load()}catch(e){E(String(e))}}
 async function rename(e:React.FormEvent<HTMLFormElement>){e.preventDefault();try{await api("company",Object.fromEntries(new FormData(e.currentTarget)),"PATCH");M(await api("me"));E("")}catch(e){E(String(e))}}
 return <div><header className="bg-[#102638] text-white p-6 flex justify-between items-center"><div><b className="text-2xl">MUNDO<span className="text-teal-300">OS</span></b><p className="text-sm text-slate-300">Do atendimento ao recebimento</p></div>{me&&<button onClick={async()=>{try{await api("logout",{})}finally{T("");M(null);P("Painel");U([])}}}>Sair</button>}</header>
 <main className="max-w-5xl mx-auto p-5">{!me?<form onSubmit={login} className="panel max-w-md mx-auto mt-12"><h1>Entrar no Mundo OS</h1><label>E-mail<input name="email" type="email" required autoComplete="username"/></label><label>Senha<input name="password" type="password" required autoComplete="current-password"/></label><button>Entrar</button><p className="text-sm text-slate-500">Ambiente de homologação • Utilize somente dados fictícios.</p></form>:<><h1>{me.company}</h1><p>{me.name} · {roles[me.role]}</p><nav className="flex flex-wrap gap-2 my-5">{["Painel",...(me.role==="admin"?["Usuários","Empresa"]:[])].map(x=><button key={x} onClick={()=>{P(x);E("")}}>{x}</button>)}</nav>{page==="Painel"?<section className="panel"><h1>Central de serviços</h1><p>Autenticação ativa. Os módulos de clientes, OS e financeiro serão adicionados nas próximas versões.</p></section>:page==="Empresa"?<form className="panel" onSubmit={rename}><h1>Empresa</h1><label>Nome<input name="name" defaultValue={me.company} required/></label><button>Salvar</button></form>:<><form className="panel" onSubmit={add}><h1>Novo usuário</h1><label>Nome<input name="name" required/></label><label>E-mail<input name="email" type="email" required/></label><label>Senha inicial<input name="password" type="password" minLength={12} required/></label><label>Perfil<select name="role">{Object.entries(roles).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><button>Cadastrar</button></form><section className="panel mt-4"><h1>Usuários da empresa</h1>{users.map(u=><div key={u.id} className="border-b border-slate-200 py-3"><b>{u.name}</b><p>{u.email} · {roles[u.role]}</p></div>)}</section></>}</>}{error&&<p role="alert" className="text-red-700 mt-4">{error}</p>}</main></div>
}
createRoot(document.getElementById("root")!).render(<App/>);
