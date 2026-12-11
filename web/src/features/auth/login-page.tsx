import { login, type AuthStatus } from "@/api/auth";
import { Alert, Button, Card, Input, Label, TextField } from "@heroui/react";
import { Disc3Icon, LockIcon, ServerOffIcon } from "lucide-react";
import { useState, type FormEvent } from "react";

type Props = {
  /** Null when the server could not be reached. */
  status: AuthStatus | null;
  onLoggedIn: () => Promise<void>;
  onRetry: () => Promise<void>;
};

export function LoginPage({ status, onLoggedIn, onRetry }: Props) {
  return (
    <div className="flex min-h-screen items-center justify-center p-4">
      <Card className="w-full max-w-sm">
        <Card.Header>
          <div className="flex items-center gap-2">
            <Disc3Icon className="text-accent h-7 w-7" />
            <p className="text-foreground text-xl font-bold">yubal-sec</p>
          </div>
        </Card.Header>
        <Card.Content>
          {status === null ? (
            <Unreachable onRetry={onRetry} />
          ) : status.password_configured ? (
            <LoginForm onLoggedIn={onLoggedIn} />
          ) : (
            <NotConfigured />
          )}
        </Card.Content>
      </Card>
    </div>
  );
}

function LoginForm({ onLoggedIn }: { onLoggedIn: () => Promise<void> }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isPending, setIsPending] = useState(false);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    if (!password || isPending) return;
    setIsPending(true);
    setError(null);
    try {
      const result = await login(password);
      if (result.success) {
        await onLoggedIn();
      } else {
        setError(result.error);
        setPassword("");
      }
    } finally {
      setIsPending(false);
    }
  }

  return (
    <form onSubmit={handleSubmit} className="flex flex-col gap-4">
      <TextField
        type="password"
        name="password"
        value={password}
        onChange={setPassword}
        isDisabled={isPending}
        autoFocus
        fullWidth
      >
        <Label>Password</Label>
        <Input autoComplete="current-password" />
      </TextField>
      {error && (
        <p role="alert" className="text-danger text-sm">
          {error}
        </p>
      )}
      <Button type="submit" isPending={isPending} isDisabled={!password}>
        <LockIcon className="h-4 w-4" />
        Log in
      </Button>
    </form>
  );
}

function NotConfigured() {
  return (
    <Alert status="warning">
      <Alert.Indicator>
        <LockIcon size={18} />
      </Alert.Indicator>
      <Alert.Content>
        <Alert.Title>No password has been set.</Alert.Title>
        <Alert.Description>
          This server lets nobody in until its administrator sets{" "}
          <code>YUBAL_AUTH_PASSWORD</code> (or{" "}
          <code>YUBAL_AUTH_PASSWORD_FILE</code>) and restarts it. To run it
          without a login, on a network you trust, set{" "}
          <code>YUBAL_AUTH=off</code>.
        </Alert.Description>
      </Alert.Content>
    </Alert>
  );
}

function Unreachable({ onRetry }: { onRetry: () => Promise<void> }) {
  const [isPending, setIsPending] = useState(false);

  async function retry() {
    setIsPending(true);
    try {
      await onRetry();
    } finally {
      setIsPending(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <Alert status="danger">
        <Alert.Indicator>
          <ServerOffIcon size={18} />
        </Alert.Indicator>
        <Alert.Content>
          <Alert.Title>The server cannot be reached.</Alert.Title>
        </Alert.Content>
      </Alert>
      <Button variant="secondary" isPending={isPending} onPress={retry}>
        Try again
      </Button>
    </div>
  );
}
