import React, { useEffect, useState } from 'react';
import { NavLink, useLocation, useNavigate } from 'react-router-dom';
import { clearToken, getToken } from '../utils/session';
import api from '../utils/api';
import { clearPrivateOfflineCache } from '../utils/cache';
import { clearBrowserBundles } from '../utils/offlineBundle';

const primary = [
  { to: '/', label: 'Overview' }, { to: '/scan', label: 'Verify medicine' },
  { to: '/batch', label: 'Batch workspace' },
  { to: '/investigation', label: 'Investigations', auth: true },
  { to: '/offline', label: 'Source availability', auth: true },
];
const secondary = [
  { to: '/pack-check', label: 'Pack check' }, { to: '/price-check', label: 'Price check' },
  { to: '/interactions', label: 'Interactions' }, { to: '/generics', label: 'Generic finder' },
  { to: '/cabinet', label: 'Cabinet' }, { to: '/map', label: 'Pharmacies' },
  { to: '/report', label: 'Report medicine' }, { to: '/regulatory-review', label: 'Regulatory review', reviewer: true },
];
export default function Navbar() {
  const [open, setOpen] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const [online, setOnline] = useState(navigator.onLine);
  const [actorRole, setActorRole] = useState(null);
  const [logoutError, setLogoutError] = useState('');
  const location = useLocation();
  const navigate = useNavigate();
  useEffect(() => {
    let active = true;
    setActorRole(null);
    getToken().then(async token => {
      if (!active) return;
      setSignedIn(Boolean(token));
      if (token) try { const actor = await api.investigationActor(); if (active) setActorRole(actor.role); }
      catch { if (active) setActorRole(null); }
    }).catch(() => {});
    const update = () => setOnline(navigator.onLine);
    window.addEventListener('online', update); window.addEventListener('offline', update);
    return () => { active = false; window.removeEventListener('online', update); window.removeEventListener('offline', update); };
  }, [location.pathname]);
  const visible = item => (!item.auth || signedIn) && (!item.reviewer || (signedIn && ['admin', 'regulator'].includes(actorRole)));
  const link = item => <NavLink key={item.to} to={item.to} onClick={() => setOpen(false)} className={({ isActive }) => `workspace-nav-link${isActive ? ' is-active' : ''}`}>{item.label}</NavLink>;
  return <>
    <header className="workspace-topbar"><NavLink to="/" className="workspace-brand" aria-label="PharmaTrace overview"><span className="workspace-brand-mark" aria-hidden="true">✳</span><span>PharmaTrace <small>Evidence intelligence</small></span></NavLink>
      <div className="workspace-topbar__right"><span className={`workspace-connection ${online ? '' : 'is-offline'}`} role="status">{online ? 'Browser online' : 'Browser offline'}</span>{signedIn ? <button className="workspace-account-button" onClick={async () => {
        setLogoutError('');
        try { await clearToken(); } catch { setLogoutError('Token storage cleanup failed; close other tabs and retry.'); return; }
        localStorage.removeItem('pharmatrace_user'); localStorage.removeItem('pharmatrace_clinic_id');
        setSignedIn(false); setActorRole(null);
        const cleanup = await Promise.allSettled([clearPrivateOfflineCache(), clearBrowserBundles()]);
        if (cleanup.some(item => item.status === 'rejected')) setLogoutError('Some local evidence storage could not be cleared. Close other PharmaTrace tabs and clear site data.');
        navigate('/');
      }}>Sign out</button> : <NavLink className="workspace-account-button" to="/clinic">Clinic sign in</NavLink>}<button className="workspace-menu-button" type="button" aria-expanded={open} aria-controls="workspace-navigation" onClick={() => setOpen(value => !value)}>{open ? 'Close menu' : 'Menu'}</button></div>
    </header>
    {logoutError && <p role="alert" className="workspace-error">{logoutError}</p>}
    <nav id="workspace-navigation" className={`workspace-sidebar${open ? ' is-open' : ''}`} aria-label="Primary navigation"><p className="workspace-nav-caption">Workspace</p>{primary.filter(visible).map(link)}<p className="workspace-nav-caption">Other tools</p>{secondary.filter(visible).map(link)}</nav>
    {open && <button className="workspace-nav-backdrop" aria-label="Close navigation" onClick={() => setOpen(false)} />}
    <nav className="workspace-mobile-nav" aria-label="Mobile navigation">{primary.filter(visible).slice(0, 4).map(link)}</nav>
  </>;
}
