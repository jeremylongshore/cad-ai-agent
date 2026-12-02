import { useAuth } from '../hooks/useAuth';
import Workspace from './Workspace';
import LoginPage from './LoginPage';

export default function HostedWorkspace() {
  const authState = useAuth();
  const { user, loading } = authState;
  if (loading) {
    return (
      <div className="flex items-center justify-center" style={{ height: '100vh' }}>
        <div className="spinner spinner--lg" role="status">
          <span className="sr-only">Loading...</span>
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <LoginPage
        onSignInWithGoogle={authState.signInWithGoogle}
        onSignInWithEmail={authState.signInWithEmail}
        onSignUpWithEmail={authState.signUpWithEmail}
        error={authState.error}
        clearError={authState.clearError}
      />
    );
  }

  return <Workspace user={user} onSignOut={authState.signOut} />;
}
