/**
 * Every module screen against the real API description: a mistyped endpoint, action or field name fails here.
 * Refresh schema.json after changing the API with `npm run schema`.
 */
import { describe, expect, it } from "vitest";
import { RESOURCES } from "../modules";
import type { Field } from "../components/ui";
import schema from "./schema.json";

const paths = schema.paths as unknown as Record<string, Record<string, any>>;
const components = schema.components.schemas as unknown as Record<string, any>;

const resolve = (s: any): any => (s?.$ref ? resolve(components[s.$ref.split("/").pop()!]) : s?.allOf ? resolve(s.allOf[0]) : s);

function properties(operation: any): string[] | null {
  const content = operation?.requestBody?.content;
  if (!content) return null;
  return Object.keys(resolve((content["application/json"] ?? Object.values<any>(content)[0]).schema)?.properties ?? {});
}

const find = (path: string) => Object.keys(paths).find((p) => p.replace(/\{[^}]+\}/g, "{}") === path);

function check(path: string, method: string, fields: Field[] = []) {
  const found = find(path);
  expect(found, `no API path ${path}`).toBeTruthy();
  const operation = paths[found!][method];
  expect(operation, `${method.toUpperCase()} ${path} is not offered`).toBeTruthy();
  if (!fields.length) return;
  const accepted = properties(operation);
  expect(accepted, `${path} takes no body`).not.toBeNull();
  for (const field of fields) expect(accepted, `${path} has no field "${field.name}"`).toContain(field.name);
}

describe.each(RESOURCES)("$slug screen", (r) => {
  const base = `/api/v1/${r.endpoint}`;
  it("matches the API", () => {
    check(base, "get");
    if (r.create) check(base, "post", r.create.fields);
    if (r.edit) check(`${base}{}/`, "patch", r.edit.fields);
    for (const a of r.actions ?? []) {
      const method = a.method ? "delete" : a.download ? "get" : "post";
      check(`${base}{}/${a.path}`, method, a.fields);
    }
  });
});

it("has no two screens with the same address", () => {
  const slugs = RESOURCES.map((r) => r.slug);
  expect(new Set(slugs).size).toBe(slugs.length);
});
