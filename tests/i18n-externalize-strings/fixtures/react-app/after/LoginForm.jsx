import React from 'react';
import { useTranslation } from 'react-i18next';
import './login.css';

export function LoginForm({ user, onSubmit }) {
  const { t } = useTranslation();
  // Sign in to continue
  return (
    <form className="login-form" data-testid="login-form" onSubmit={onSubmit}>
      <h1>{t('login_form.title.sign_in')}</h1>
      <p>{t('login_form.text.hello', { firstName: user.firstName })}</p>
      <input type="email" placeholder={t('login_form.placeholder.email_address')} aria-label={t('login_form.aria_label.email')} />
      <input type="password" placeholder={t('login.passwordPlaceholder')} />
      <button type="submit" className="btn btn-primary">{t('login_form.button.sign_in')}</button>
      <button type="button">{t('common.cancel')}</button>
      <a href="/forgot">{t('login_form.link.forgot_password')}</a>
      <span className="badge">{t('login_form.text.new')}</span>
      {user.admin && <AdminBadge />}
      {items.map(i => <li key={i.id}>{i.name}</li>)}
      <p>{t('common.cancel')}</p>
    </form>
  );
}

export function save(api) {
  const opts = { message: t('login_form.message.changes_saved_successfully'), kind: 'success' };
  alert(t('login_form.message.password_updated'));
  console.log("login form submitted by user");
  return api.post("/login", { type: "credentials" });
}
