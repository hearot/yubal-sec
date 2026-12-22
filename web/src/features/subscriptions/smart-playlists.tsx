import type {
  SmartPlaylists as Presets,
  Subscription,
} from "@/api/subscriptions";
import { Button, Popover } from "@heroui/react";
import { SlidersHorizontalIcon } from "lucide-react";
import { useState } from "react";

const choices = [
  { value: "never_played", label: "Never played" },
  { value: "favorites", label: "Favorites" },
  { value: "rediscover", label: "Rediscover" },
] as const;

type Props = {
  selected: Presets;
  onChange: (selection: Presets) => void;
  disabled?: boolean;
};

export function SmartPlaylists({ selected, onChange, disabled }: Props) {
  return (
    <fieldset disabled={disabled}>
      <legend className="sr-only">Navidrome smart playlists</legend>
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm">
        {choices.map(({ value, label }) => (
          <label
            key={value}
            className="flex cursor-pointer items-center gap-2 py-1"
          >
            <input
              type="checkbox"
              className="accent-accent size-4"
              value={value}
              checked={selected.includes(value)}
              onChange={(event) =>
                onChange(
                  event.target.checked
                    ? [...selected, value]
                    : selected.filter((item) => item !== value),
                )
              }
            />
            {label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

type EditorProps = {
  subscription: Subscription;
  onSave: (id: string, selected: Presets) => Promise<boolean>;
};

export function SmartPlaylistEditor({ subscription, onSave }: EditorProps) {
  const [open, setOpen] = useState(false);
  const [saving, setSaving] = useState(false);
  const [selected, setSelected] = useState<Presets>([]);
  const presets = subscription.smart_playlists ?? [];

  async function save() {
    setSaving(true);
    try {
      if (await onSave(subscription.id, selected)) setOpen(false);
    } finally {
      setSaving(false);
    }
  }

  return (
    <Popover
      isOpen={open}
      onOpenChange={(next) => {
        if (next) setSelected(presets);
        setOpen(next);
      }}
    >
      <Button
        variant="ghost"
        size="sm"
        className="text-muted -ml-2 h-7 text-xs"
        aria-label={`Edit smart playlists for ${subscription.name}`}
      >
        <SlidersHorizontalIcon size={13} />
        Smart playlists{presets.length > 0 && ` · ${presets.length}`}
      </Button>
      <Popover.Content placement="bottom start">
        <Popover.Dialog className="w-64 max-w-[85vw] space-y-3">
          <Popover.Heading>Smart playlists</Popover.Heading>
          <p className="text-muted text-xs">
            Changes apply on the next sync. Rediscover includes tracks last
            played more than 90 days ago.
          </p>
          <SmartPlaylists
            selected={selected}
            onChange={setSelected}
            disabled={saving}
          />
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="ghost" onPress={() => setOpen(false)}>
              Cancel
            </Button>
            <Button size="sm" isPending={saving} onPress={save}>
              Save
            </Button>
          </div>
        </Popover.Dialog>
      </Popover.Content>
    </Popover>
  );
}
