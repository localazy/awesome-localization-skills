import { useState } from 'react';

export default function Newsletter({ unread, user }: { unread: number; user: { firstName: string } }) {
  const [email, setEmail] = useState('');
  const [error, setError] = useState('');
  const submit = () => {
    if (!email.includes('@')) {
      setError('Please enter a valid email address');
      return;
    }
    alert('Thanks for subscribing!');
  };
  return (
    <section aria-label="Newsletter signup">
      <h2>Stay in the loop</h2>
      <p>
        Hello, {user.firstName}! You have {unread} unread {unread === 1 ? 'message' : 'messages'}.
      </p>
      <p>
        By subscribing you agree to our <a href="/terms">Terms of Service</a> and{' '}
        <a href="/privacy">Privacy Policy</a>.
      </p>
      <input type="email" value={email} placeholder="Your email" title="Your email address" onChange={(e) => setEmail(e.target.value)} />
      <button onClick={submit}>Subscribe</button>
      {error && <p role="alert">{error}</p>}
      <p>{'Showing ' + unread + ' of 50 destinations'}</p>
      <p>{`Last updated ${new Date().toLocaleDateString()} by ${user.firstName}`}</p>
      <small>Beta</small>
    </section>
  );
}
