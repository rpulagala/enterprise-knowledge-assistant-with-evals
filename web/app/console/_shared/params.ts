/** The address of a console screen holds its whole state, so a view can be shared and the back button works. */
export type SearchParams = Promise<Record<string, string | string[] | undefined>>;
export type Params = Record<string, string>;

/** A parameter that is given twice counts once. */
export async function readParams(search: SearchParams): Promise<Params> {
  const found = Object.entries(await search).map(([name, value]) => [name, Array.isArray(value) ? value[0] : value]);
  return Object.fromEntries(found.filter(([, value]) => value));
}

/** Only a value that the API knows is sent to it, so an old or mistyped link shows everything instead of an error. */
export function known<T extends string>(value: string | undefined, names: Record<T, string>): T | undefined {
  return value && Object.hasOwn(names, value) ? (value as T) : undefined;
}
