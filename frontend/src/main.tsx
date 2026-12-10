import React, {useEffect,useState} from "react";
import {createRoot} from "react-dom/client";
import "./style.css";
function App(){
 const [health,setHealth]=useState("Verificando...");
 useEffect(()=>{fetch("/api/health").then(r=>{if(!r.ok)throw Error();return r.json()}).then(()=>setHealth("API e banco disponíveis")).catch(()=>setHealth("API ou banco indisponível"))},[]);
 return <div className="min-h-screen"><header className="bg-[#102638] text-white p-6"><div className="text-3xl font-bold">MUNDO<span className="text-teal-300">OS</span></div><div className="text-slate-300">Do atendimento ao recebimento</div></header><main className="max-w-5xl mx-auto p-6"><h1 className="text-2xl font-bold">Central de serviços técnicos</h1><p className="text-slate-500 my-3">Versão 0.1.0 — Base de infraestrutura, não destinada a produção.</p><section className="rounded-xl bg-white p-6 border border-slate-200"><h2 className="font-bold">Status da instalação</h2><p className="mt-3">{health}</p></section><div className="grid sm:grid-cols-2 gap-4 mt-5">{["Clientes e equipamentos","Ordens de serviço","Supervisão técnica","Financeiro"].map(x=><section key={x} className="bg-white rounded-xl border border-slate-200 p-5"><h2 className="font-semibold">{x}</h2><p className="text-slate-500 text-sm">Módulo em desenvolvimento</p></section>)}</div></main></div>
}
createRoot(document.getElementById("root")!).render(<App/>);
