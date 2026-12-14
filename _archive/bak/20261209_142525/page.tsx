"use client";

import { useEffect, useState } from "react";
import { motion, useReducedMotion } from "framer-motion";
import "./page.css";
import { fleetDemo } from "./fleet-demo";
import { PricingBuilder } from "../components/PricingBuilder";

const navItems = [
  ["Platform", "platform"],
  ["Copilot", "copilot"],
  ["Operations", "operations"],
  ["Compliance", "compliance"],
  ["Security", "security"],
  ["Pricing", "pricing"],
];

const suites = [
  ["01", "Live GPS & Trips", "Vehicle search, route playback, ignition, speed, odometer, engine hours and fuel telemetry."],
  ["02", "AI Fleet Assistant", "Natural-language insights across fleet data and company knowledge bases."],
  ["03", "Maintenance & Workshop", "Schedules, DTC alerts, work orders, technicians, parts and stock valuation."],
  ["04", "Compliance & M-Tag", "Pakistan and UAE documents, expiry radar, tolls, permits and regulatory alerts."],
  ["05", "Driver Safety & DVIR", "Inspections, defect escalation, safety events and driver scores."],
  ["06", "Fuel & MIS Analytics", "Efficiency benchmarks, liters consumed, category reports and historical imports."],
];

const roadmap = [
  "WhatsApp and SMS alert automation",
  "Fuel theft and idling intelligence",
  "AI dashcam and video telematics",
  "ERP and government API integrations",
];

function Reveal({ children, className = "", delay = 0 }: { children: React.ReactNode; className?: string; delay?: number }) {
  const reduce = useReducedMotion();
  return (
    <motion.div
      className={className}
      initial={false}
      whileInView={reduce ? undefined : { opacity: 1, y: 0 }}
      viewport={{ once: true, amount: 0.15 }}
      transition={{ duration: 0.65, delay, ease: [0.22, 1, 0.36, 1] }}
    >
      {children}
    </motion.div>
  );
}

function Counter({ value, suffix = "" }: { value: number; suffix?: string }) {
  const [count, setCount] = useState(0);
  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduce) { setCount(value); return; }
    let frame = 0;
    const started = performance.now();
    const tick = (now: number) => {
      const progress = Math.min((now - started) / 1400, 1);
      setCount(Math.round(value * (1 - Math.pow(1 - progress, 3))));
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return <>{count.toLocaleString()}{suffix}</>;
}

export default function HomePage() {
  const [query, setQuery] = useState(fleetDemo.copilotQueries[0]);
  const [menuOpen, setMenuOpen] = useState(false);
  const [theme, setTheme] = useState<"dark" | "light">("dark");

  useEffect(() => {
    const savedTheme = window.localStorage.getItem("ai-telematics-theme");
    if (savedTheme === "light" || (!savedTheme && window.matchMedia("(prefers-color-scheme: light)").matches)) {
      setTheme("light");
    }
  }, []);

  const toggleTheme = () => {
    const nextTheme = theme === "dark" ? "light" : "dark";
    setTheme(nextTheme);
    window.localStorage.setItem("ai-telematics-theme", nextTheme);
  };

  const scrollTo = (id: string) => {
    document.getElementById(id)?.scrollIntoView({ behavior: "smooth" });
    setMenuOpen(false);
  };

  return (
    <main className={`fleet-page ${theme}`}>
      <nav className="fleet-nav" aria-label="Primary navigation">
        <button className="fleet-brand" onClick={() => scrollTo("top")} aria-label="AI-Telematics home">
          <span className="brand-mark" />
          <span>AI-TELEMATICS</span>
        </button>
        <button className="mobile-toggle" onClick={() => setMenuOpen(!menuOpen)} aria-expanded={menuOpen}>Menu</button>
        <div className={`nav-links ${menuOpen ? "is-open" : ""}`}>
          {navItems.map(([label, id]) => (
            <button key={id} onClick={() => scrollTo(id)}>{label}</button>
          ))}
        </div>
        <div className="nav-actions">
          <button className="theme-toggle" onClick={toggleTheme} aria-label={`Switch to ${theme === "dark" ? "light" : "dark"} mode`}>
            <span className="theme-track"><span className="theme-thumb">{theme === "dark" ? "☾" : "☀"}</span></span>
          </button>
          <button className="nav-demo" onClick={() => { window.location.href = "/admin"; }}>PORTAL LOGIN <span>→</span></button>
          <button className="nav-demo" onClick={() => { window.location.href = "/admin?register=1"; }}>REGISTER <span>→</span></button>
          <button className="nav-demo" onClick={() => scrollTo("demo")}>Book Demo <span>↗</span></button>
        </div>
      </nav>

      <section className="hero" id="top">
        <div className="hero-grid" />
        <div className="orb orb-one" /><div className="orb orb-two" />
        <Reveal className="hero-copy">
          <div className="eyebrow pill"><span className="status-dot" /> Enterprise Fleet Intelligence</div>
          <h1>Total Fleet Intelligence <span>— From 10 Vehicles to 100,000+</span></h1>
          <p className="hero-subtitle">One AI-powered command center for live GPS tracking, predictive maintenance, workshop operations, compliance, driver safety, and fleet intelligence.</p>
          <div className="hero-actions">
            <button className="primary-button" onClick={() => scrollTo("demo")}>Book a Live Demo <span>↗</span></button>
            <button className="secondary-button" onClick={() => scrollTo("platform")}>Explore Platform <span>↓</span></button>
          </div>
          <div className="trust-row">
            <span>103,301+ Connected Vehicles</span><span>AI Fleet Copilot</span><span>Global Compliance</span><span>10 Languages</span>
          </div>
        </Reveal>
        <motion.div className="hero-console" initial={{ opacity: 0, scale: 0.94, x: 30 }} animate={{ opacity: 1, scale: 1, x: 0 }} transition={{ duration: 1, delay: 0.2 }}>
          <div className="console-bar"><span /><span /><span /><b>FLEET COMMAND // LIVE DEMO</b></div>
          <div className="map-preview">
            <div className="map-road road-a" /><div className="map-road road-b" /><div className="map-road road-c" />
            <svg className="route-svg" viewBox="0 0 700 390" aria-hidden="true">
              <motion.path d="M58 312 C160 280, 180 150, 300 210 S470 300, 630 92" fill="none" stroke="#00ffff" strokeWidth="2" strokeDasharray="7 8" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 2.5, repeat: Infinity, repeatType: "reverse" }} />
            </svg>
            {[
              ["TRK-4821", "18%", "72%", "Moving"],
              ["VAN-1094", "58%", "44%", "Idle"],
              ["BUS-3308", "76%", "69%", "Parked"],
            ].map(([name, left, top, status], i) => (
              <motion.div key={name} className={`vehicle-pin ${status.toLowerCase()}`} style={{ left, top }} animate={{ y: [0, -5, 0] }} transition={{ duration: 2.5, delay: i * .35, repeat: Infinity }}>
                <span /> <b>{name}</b><small>{status}</small>
              </motion.div>
            ))}
          </div>
          <div className="console-telemetry">
            {[[ "103,301", "CONNECTED" ], [ "8,407", "MOVING" ], [ "94", "OFFLINE" ]].map(([a,b]) => <div key={b}><strong>{a}</strong><span>{b}</span></div>)}
          </div>
        </motion.div>
      </section>

      <section className="stats-band" aria-label="Enterprise statistics">
        {[["103,301", "+", "Connected vehicles"], ["24/7", "", "Fleet visibility"], ["10", "", "Supported languages"], ["6", "", "Operational suites"]].map(([value, suffix, label], i) => (
          <Reveal className="stat" delay={i * .08} key={label}><strong><Counter value={Number(value.replace(",", ""))} suffix={suffix} /></strong><span>{label}</span></Reveal>
        ))}
      </section>

      <section className="section visibility" id="platform">
        <Reveal className="section-heading"><p className="eyebrow">01 — FLEET VISIBILITY</p><h2>Every vehicle. Every movement. <span>One operational view.</span></h2></Reveal>
        <Reveal className="fleet-window">
          <aside className="fleet-sidebar"><b>Fleet / Live</b>{["All vehicles", "Moving", "Idle", "Parked", "Offline"].map((x,i)=><button key={x} className={i===0?"active":""}><span>{x}</span><b>{["103,301","8,407","2,118","91,684","1,092"][i]}</b></button>)}</aside>
          <div className="large-map">
            <div className="map-grid" /><div className="route-line route-line-a" /><div className="route-line route-line-b" />
            {fleetDemo.vehicles.map((v,i)=><div className={`map-marker m${i+1}`} key={v.name}><span /><div><b>{v.name}</b><small>{v.status} · {v.speed}</small></div></div>)}
            <div className="demo-tag">DEMONSTRATION DATA · NOT LIVE TELEMETRY</div>
          </div>
          <aside className="telemetry-panel"><p className="eyebrow">Selected vehicle</p><h3>TRK-4821</h3><div className="live-row"><span className="status-dot" /> Moving</div>{[["Speed","72 km/h"],["Ignition","ON"],["Odometer","248,912 km"],["Engine hours","6,821 h"],["Fuel","64%"],["Efficiency","8.4 km/L"]].map(([k,v])=><div className="telemetry-row" key={k}><span>{k}</span><b>{v}</b></div>)}</aside>
        </Reveal>
      </section>

      <section className="section copilot-section" id="copilot">
        <Reveal className="section-heading split-heading"><div><p className="eyebrow">02 — CONVERSATIONAL FLEET AI</p><h2>Ask your fleet. <span>Get operational answers.</span></h2></div><p>Fleet Copilot connects natural-language queries to operational data and company knowledge.</p></Reveal>
        <Reveal className="copilot-window">
          <aside className="copilot-profile"><div className="ai-core"><span /></div><b>Fleet Copilot</b><small>Operational intelligence</small><div className="profile-status"><span className="status-dot" /> SQL + RAG READY</div></aside>
          <div className="chat-panel">
            <div className="chat-query"><span>You</span><p>{query}</p></div>
            <motion.div className="chat-answer" initial={{ opacity: 0 }} whileInView={{ opacity: 1 }} viewport={{ once: true }}><span>AI-Telematics</span><p><b>Answer based on demonstration fleet data</b><br/>The maintenance view identifies trucks matching your request. Review the work-order queue before assigning technicians.</p><div className="typing-dots"><i /><i /><i /></div></motion.div>
            <div className="insight-grid"><div><small>Matched records</small><strong>12</strong></div><div><small>Overdue</small><strong>5</strong></div><div><small>Source</small><strong>Fleet DB + Knowledge</strong></div></div>
          </div>
          <div className="query-list"><p className="eyebrow">Try a query</p>{fleetDemo.copilotQueries.map((q,i)=><button key={q} className={q===query?"active":""} onClick={()=>setQuery(q)}><span>0{i+1}</span>{q}</button>)}</div>
        </Reveal>
      </section>

      <section className="section operations" id="operations">
        <Reveal className="section-heading"><p className="eyebrow">03 — COMPLETE FLEET OPERATIONS</p><h2>Six connected suites.<br/><span>One enterprise OS.</span></h2></Reveal>
        <div className="suite-grid">{suites.map(([n,title,body],i)=><Reveal className="suite-card" delay={i*.06} key={title}><div className="suite-top"><span>{n}</span><i /></div><h3>{title}</h3><p>{body}</p><button onClick={()=>scrollTo("platform")}>Explore module <span>↗</span></button></Reveal>)}</div>
      </section>

      <section className="section workflow-section">
        <Reveal className="section-heading"><p className="eyebrow">04 — MAINTENANCE WORKFLOW</p><h2>From fault detection to completed repair.</h2></Reveal>
        <Reveal className="workflow-board">
          {["Vehicle Alert","Maintenance Schedule","Work Order","Technician","Repair","Completed"].map((step,i)=><div className="workflow-step" key={step}><span>0{i+1}</span><motion.div className="workflow-node" animate={{ borderColor: ["rgba(255,255,255,.12)","rgba(0,255,255,.7)","rgba(255,255,255,.12)"] }} transition={{ duration: 3, delay:i*.45, repeat:Infinity }}><b>{step}</b><small>{["DTC P0171","Kilometer threshold","WO-1842","Assignment","In progress","Quality checked"][i]}</small></motion.div>{i<5&&<div className="workflow-arrow">→</div>}</div>)}
        </Reveal>
      </section>

      <section className="section compliance" id="compliance">
        <Reveal className="section-heading split-heading"><div><p className="eyebrow">05 — GLOBAL COMPLIANCE</p><h2>Connected regulatory <span>compliance intelligence.</span></h2></div><div className="global-compliance-badge"><span className="status-dot" /> Worldwide fleet view</div></Reveal>
        <Reveal className="compliance-window">
          <div className="expiry-radar"><p className="eyebrow">30-day expiry radar</p><div className="radar-ring"><div className="radar-sweep" /><strong>7</strong><span>documents to review</span></div><div className="expiry-legend"><span><i className="green" />Valid</span><span><i className="yellow" />Expiring Soon</span><span><i className="red" />Expired</span></div></div>
          <div className="document-list">{[
            ["Vehicle Fitness & Registration","Pakistan"],
            ["Excise & Route Permits","Pakistan"],
            ["Commercial Insurance","Pakistan"],
            ["M-Tag & Toll Balances","Pakistan"],
            ["RTA Mulkiya & Passing","United Arab Emirates"],
            ["Driving Licenses & Salik","United Arab Emirates"],
          ].map(([doc,region],i)=><div className="document-row" key={doc}><div><b>{doc}</b><small>{region} · Multi-currency compatible</small></div><span className={i===2?"expired":i===3?"soon":"valid"}>{i===2?"Expired":i===3?"Expiring Soon":"Valid"}</span></div>)}</div>
        </Reveal>
      </section>

      <section className="section mobile-section">
        <Reveal className="section-heading"><p className="eyebrow">06 — MOBILE OPERATIONS</p><h2>Field workflows,<br/><span>where work happens.</span></h2></Reveal>
        <Reveal className="mobile-showcase">
          <div className="phone phone-driver"><div className="phone-speaker" /><div className="phone-screen"><p>DRIVER APP</p><h3>Trip in progress</h3><div className="phone-map"><span /><i /></div><div className="phone-actions"><b>Start DVIR</b><b>Trip Log</b></div></div></div>
          <div className="mobile-features">{["Trip logs and live assignments","Pre-trip and post-trip DVIR","Push alert capability","Technician work-order updates","English, Urdu and RTL support"].map((x,i)=><div key={x}><span>0{i+1}</span><b>{x}</b></div>)}</div>
          <div className="phone phone-tech"><div className="phone-speaker" /><div className="phone-screen"><p>TECHNICIAN APP</p><h3>Work Order WO-1842</h3><div className="job-check"><span>✓</span><div><b>Replace oil filter</b><small>Completed</small></div></div><div className="job-check"><span>•</span><div><b>Inspect brake pads</b><small>In progress</small></div></div><div className="phone-actions"><b>Update Job</b></div></div></div>
        </Reveal>
      </section>

      <section className="section comparison">
        <Reveal className="section-heading"><p className="eyebrow">07 — WHY AI-TELEMATICS</p><h2>From fleet tracking to <span>fleet intelligence.</span></h2></Reveal>
        <Reveal className="comparison-table"><div className="comparison-head"><span>Capability</span><span>Basic GPS Tracking</span><span>AI-Telematics OS</span></div>{[["GPS tracking","✓","✓"],["Conversational AI","—","✓"],["Predictive maintenance","—","✓"],["Workshop management","—","✓"],["Spare parts inventory","—","✓"],["Digital inspections","—","✓"],["Fuel intelligence","Limited","✓"],["Regional compliance","—","✓"],["Multilingual support","—","10 languages"]].map(row=><div className="comparison-row" key={row[0]}><b>{row[0]}</b><span>{row[1]}</span><strong>{row[2]}</strong></div>)}</Reveal>
      </section>

      <section className="section security" id="security">
        <Reveal className="section-heading"><p className="eyebrow">08 — SECURITY AND SCALE</p><h2>Enterprise-ready architecture.</h2></Reveal>
        <div className="security-grid">{[["ROLE-BASED ACCESS","Admin, Manager, Technician and Driver roles"],["HIGH-THROUGHPUT DATA","PostgreSQL and FastAPI architecture"],["GPS INGESTION","Existing Traccar GPS ingestion"],["DEPLOYMENT","Cloud and on-premise flexibility"]].map(([title,body],i)=><Reveal className="security-card" delay={i*.07} key={title}><span>0{i+1}</span><h3>{title}</h3><p>{body}</p></Reveal>)}</div>
      </section>

      <section className="section roadmap-section">
        <Reveal className="section-heading split-heading"><div><p className="eyebrow">09 — PLANNED CAPABILITIES</p><h2>Roadmap.</h2></div><p>Capabilities below are planned and are not represented as currently live.</p></Reveal>
        <div className="roadmap-list">{roadmap.map((x,i)=><Reveal className="roadmap-row" delay={i*.06} key={x}><span>0{i+1}</span><b>{x}</b><small>PLANNED</small></Reveal>)}</div>
      </section>

      <PricingBuilder />

      <section className="final-cta" id="demo">
        <div className="cta-grid" /><Reveal className="cta-content"><p className="eyebrow">ENTERPRISE FLEET INTELLIGENCE</p><h2>Take Complete<br/><span>Control of Your Fleet.</span></h2><p>Discover how AI-Telematics transforms fleet operations into an intelligent, connected ecosystem.</p><button className="primary-button" onClick={() => window.location.href="mailto:demo@ai-telematics.com?subject=AI-Telematics%20Live%20Demo"}>Book a Live Demo <span>↗</span></button></Reveal>
      </section>
    </main>
  );
}
