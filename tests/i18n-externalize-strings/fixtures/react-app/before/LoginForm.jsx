import React from 'react';
import { useTranslation } from 'react-i18next';
import './login.css';

export function LoginForm({ user, onSubmit }) {
  const { t } = useTranslation();
  // Sign in to continue
  return (
    <form className="login-form" data-testid="login-form" onSubmit={onSubmit}>
      <h1>Sign in to your account</h1>
      <p>Hello, {user.firstName}! Welcome back.</p>
      <input type="email" placeholder="Email address" aria-label="Email" />
      <input type="password" placeholder={t('login.passwordPlaceholder')} />
      <button type="submit" className="btn btn-primary">Sign in</button>
      <button type="button">{t('common.cancel')}</button>
      <a href="/forgot">Forgot password?</a>
      <span className="badge">New</span>
      {user.admin && <AdminBadge />}
      {items.map(i => <li key={i.id}>{i.name}</li>)}
      <p>Cancel</p>
    </form>
  );
}

export function save(api) {
  const opts = { message: 'Changes saved successfully', kind: 'success' };
  alert('Password updated');
  console.log("login form submitted by user");
  return api.post("/login", { type: "credentials" });
}
