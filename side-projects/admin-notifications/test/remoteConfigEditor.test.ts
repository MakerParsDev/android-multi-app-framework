import { afterEach, describe, expect, it, vi } from "vitest";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import RemoteConfigPanel from "../src/components/RemoteConfigPanel";
import { saveRemoteConfigVersion } from "../src/helpers";
import type { RemoteConfigEntry } from "../src/types";

const entry: RemoteConfigEntry = {
  key: "synthetic_key", value: "new value", description: "draft",
  valueType: "string", groupKey: "synthetic_group",
};
const endpoint = "https://worker.example.invalid/adminUpdateRemoteConfig";
const version = '"displayed-version"';

afterEach(() => vi.unstubAllGlobals());

describe("version-bound Remote Config editor", () => {
  it("sends the displayed version with the edited parameter", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({ success: true }), { status: 200 }));
    vi.stubGlobal("fetch", fetchMock);
    await saveRemoteConfigVersion(endpoint, entry, version);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe(endpoint);
    expect(init).toMatchObject({ method: "POST", credentials: "include" });
    expect(JSON.parse(init.body)).toEqual({
      key: entry.key, value: entry.value, description: entry.description,
      groupName: entry.groupKey, expectedEtag: version,
    });
  });

  it.each(["", " ", "*"])("does not send an update without a concrete version (%s)", async (etag) => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    await expect(saveRemoteConfigVersion(endpoint, entry, etag)).rejects.toThrow("Refresh");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("preserves the conflict message and does not retry or overwrite", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(JSON.stringify({
      error: "Remote Config changed. Refresh before saving again.",
    }), { status: 409 }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(saveRemoteConfigVersion(endpoint, entry, version)).rejects.toThrow("Remote Config changed");
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("shows the missing-version stop and explains that refreshing discards drafts", () => {
    const markup = renderToStaticMarkup(createElement(RemoteConfigPanel, {
      entries: [entry], etag: "", loading: false, savingKey: null, error: "", message: "",
      onRefresh: vi.fn(), onSave: vi.fn(),
    }));
    expect(markup).toContain("Version unavailable. Refresh before saving.");
    expect(markup).toContain("Refreshing reloads values and discards unsaved edits.");
    expect(markup).toMatch(/<textarea[^>]*readonly/i);
  });

  it("prevents refresh and additional edits while saving", () => {
    const markup = renderToStaticMarkup(createElement(RemoteConfigPanel, {
      entries: [entry], etag: version, loading: false, savingKey: entry.key, error: "", message: "",
      onRefresh: vi.fn(), onSave: vi.fn(),
    }));
    expect(markup).toMatch(/<button[^>]*disabled[^>]*>Refresh<\/button>/);
    expect(markup).toMatch(/<textarea[^>]*readonly/i);
  });
});
