import {
  createApiKey,
  listApiKeys,
  revokeApiKey,
  type ApiKeyCreated,
  type ApiKeyList,
  type Result,
} from "@/api/auth";
import { EmptyState } from "@/components/common/empty-state";
import { useAuth } from "@/features/auth/auth-context";
import { showErrorToast, showSuccessToast } from "@/lib/toast";
import {
  Alert,
  Button,
  Card,
  Input,
  Label,
  Spinner,
  TextField,
} from "@heroui/react";
import {
  CheckIcon,
  CopyIcon,
  KeyRoundIcon,
  PlusIcon,
  ShieldOffIcon,
  Trash2Icon,
} from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";

function formatDate(value: string | null): string {
  if (!value) return "never";
  // The server sends UTC, without saying so
  const date = new Date(
    /[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`,
  );
  return date.toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function AccessPage() {
  const { authEnabled } = useAuth();

  if (!authEnabled) {
    return (
      <Alert status="warning">
        <Alert.Indicator>
          <ShieldOffIcon size={18} />
        </Alert.Indicator>
        <Alert.Content>
          <Alert.Title>This server has no login.</Alert.Title>
          <Alert.Description>
            It runs with <code>YUBAL_AUTH=off</code>: whoever can reach it can
            use it, and there are no API keys to manage. Remove that setting and
            set <code>YUBAL_AUTH_PASSWORD</code> to protect it.
          </Alert.Description>
        </Alert.Content>
      </Alert>
    );
  }

  return <ApiKeys />;
}

function ApiKeys() {
  const [keys, setKeys] = useState<ApiKeyList | null>(null);
  const [name, setName] = useState("");
  const [isCreating, setIsCreating] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);
  const [created, setCreated] = useState<ApiKeyCreated | null>(null);

  const show = useCallback((result: Result<ApiKeyList>) => {
    if (result.success) {
      setKeys(result.data);
    } else {
      showErrorToast("API keys", result.error);
    }
  }, []);

  const refresh = useCallback(async () => {
    show(await listApiKeys());
  }, [show]);

  useEffect(() => {
    let mounted = true;
    listApiKeys().then((result) => {
      if (mounted) show(result);
    });
    return () => {
      mounted = false;
    };
  }, [show]);

  async function handleCreate(event: FormEvent) {
    event.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || isCreating) return;
    setIsCreating(true);
    try {
      const result = await createApiKey(trimmed);
      if (result.success) {
        setCreated(result.data);
        setName("");
        await refresh();
      } else {
        showErrorToast("API keys", result.error);
      }
    } finally {
      setIsCreating(false);
    }
  }

  async function handleRevoke(id: string, keyName: string) {
    setRevokingId(id);
    try {
      const result = await revokeApiKey(id);
      if (result.success) {
        if (created?.id === id) setCreated(null);
        showSuccessToast("API key revoked", `"${keyName}" no longer works`);
        await refresh();
      } else {
        showErrorToast("API keys", result.error);
      }
    } finally {
      setRevokingId(null);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      <div>
        <h1 className="text-foreground text-xl font-semibold">API keys</h1>
        <p className="text-muted mt-1 text-sm">
          A key lets a program use this server without the password: the browser
          extension, a bot, a script. Give each its own, so that one can be
          revoked without touching the others.
        </p>
      </div>

      <Card>
        <Card.Content>
          <form onSubmit={handleCreate} className="flex items-end gap-2">
            <TextField
              value={name}
              onChange={setName}
              isDisabled={isCreating}
              maxLength={100}
              fullWidth
            >
              <Label>New key</Label>
              <Input placeholder="What it is for, e.g. Browser extension" />
            </TextField>
            <Button
              type="submit"
              isPending={isCreating}
              isDisabled={!name.trim()}
            >
              <PlusIcon className="h-4 w-4" />
              Create
            </Button>
          </form>
        </Card.Content>
      </Card>

      {created && (
        <NewKey created={created} onDismiss={() => setCreated(null)} />
      )}

      <Card>
        <Card.Content>
          {keys === null ? (
            <div className="flex justify-center py-8">
              <Spinner />
            </div>
          ) : keys.items.length === 0 ? (
            <EmptyState
              icon={KeyRoundIcon}
              title="No API keys yet"
              description="Create one above for each program that should reach this server."
            />
          ) : (
            <ul className="divide-separator divide-y">
              {keys.items.map((key) => (
                <li key={key.id} className="flex items-center gap-3 py-3">
                  <KeyRoundIcon className="text-muted h-4 w-4 shrink-0" />
                  <div className="min-w-0 flex-1">
                    <p className="text-foreground truncate text-sm font-medium">
                      {key.name}
                    </p>
                    <p className="text-muted truncate text-xs">
                      <span className="font-mono">{key.prefix}…</span> · created{" "}
                      {formatDate(key.created_at)} · last used{" "}
                      {formatDate(key.last_used_at)}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant="danger-soft"
                    isPending={revokingId === key.id}
                    onPress={() => handleRevoke(key.id, key.name)}
                  >
                    <Trash2Icon className="h-4 w-4" />
                    Revoke
                  </Button>
                </li>
              ))}
            </ul>
          )}
          {keys !== null && keys.configured_keys > 0 && (
            <p className="text-muted mt-3 text-xs">
              {keys.configured_keys === 1
                ? "One more key is"
                : `${keys.configured_keys} more keys are`}{" "}
              set in the configuration of the server (<code>YUBAL_API_KEY</code>
              , <code>YUBAL_API_KEY_FILE</code>) and can only be changed there.
            </p>
          )}
        </Card.Content>
      </Card>
    </div>
  );
}

function NewKey({
  created,
  onDismiss,
}: {
  created: ApiKeyCreated;
  onDismiss: () => void;
}) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
    } catch {
      // No clipboard (plain http on another machine): the key is selectable
      showErrorToast("Copy failed", "Select the key and copy it by hand");
    }
  }

  return (
    <Alert status="success">
      <Alert.Indicator>
        <KeyRoundIcon size={18} />
      </Alert.Indicator>
      <Alert.Content>
        <Alert.Title>Key “{created.name}” created</Alert.Title>
        <Alert.Description>
          Copy it now: it is not kept, and will not be shown again.
        </Alert.Description>
        <code className="bg-surface-secondary mt-2 block rounded-lg p-2 font-mono text-xs break-all select-all">
          {created.key}
        </code>
        <div className="mt-3 flex gap-2">
          <Button size="sm" onPress={copy}>
            {copied ? (
              <CheckIcon className="h-4 w-4" />
            ) : (
              <CopyIcon className="h-4 w-4" />
            )}
            {copied ? "Copied" : "Copy"}
          </Button>
          <Button size="sm" variant="ghost" onPress={onDismiss}>
            Done
          </Button>
        </div>
      </Alert.Content>
    </Alert>
  );
}
