export default function Login({user, attempts}) {
  return (
    <form>
      <h1>Sign in to Taskwave</h1>
      {err && <p className="error">Invalid credentials. You have {3 - attempts} attempts left.</p>}
      <p>Welcome back, {user.name}! You have {user.count} new notifications.</p>
      <p>By continuing you agree to the <a href="/tos">Terms</a>.</p>
      <p>Trusted by <b>10,000</b> teams</p>
    </form>
  );
}
