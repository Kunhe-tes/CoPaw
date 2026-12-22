const MASK = "******";
export const CONFIGURED_SECRET = Symbol("configured channel secret");

export function isChannelSecretField(key: string): boolean {
  const name = key
    .replace(/([A-Z])([A-Z][a-z])/g, "$1_$2")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .replace(/-/g, "_");
  return (
    /(?:^|_)(secret|password|token|credentials?|auth|api_key|private_key|encrypt_key|access_key|secret_key)$/.test(
      name,
    ) ||
    name === "ak" ||
    name === "sk"
  );
}

function mapSecretFields(
  value: unknown,
  map: (secret: unknown) => unknown,
  secret = false,
): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => mapSecretFields(item, map, secret));
  }
  if (value !== null && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        key,
        mapSecretFields(item, map, secret || isChannelSecretField(key)),
      ]),
    );
  }
  return secret ? map(value) : value;
}

export function channelFormValues(config: Record<string, unknown>) {
  return mapSecretFields(config, (value) =>
    value === MASK ? CONFIGURED_SECRET : value,
  ) as Record<string, unknown>;
}

export function channelUpdateValues(values: Record<string, unknown>) {
  let hasLiteralMask = false;
  const payload = mapSecretFields(values, (value) => {
    if (value === MASK) hasLiteralMask = true;
    return value === CONFIGURED_SECRET ? MASK : value;
  });
  return hasLiteralMask ? null : (payload as Record<string, unknown>);
}
