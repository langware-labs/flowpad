/**
 * The app dock's pointer grammar:
 * `/dock/app/<artifact|micro_app|service_endpoint>-<uuid>[?runtime=…]`.
 *
 * Every form resolves to the ServiceEndpoints that serve the app. An app built
 * from source is addressed by its ARTIFACT, because which endpoint shows is
 * DERIVED at render time; a webapp ASSET by its definition; a bare dev server by
 * its endpoint. These pin that the URL carries identity plus a preference, and
 * never a port — a port in the pointer is how a dev server that has since died
 * becomes the app's identity.
 */
import { describe, expect, it } from 'vitest';
import { appDockAddress } from '@src/navigation/app-dock';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';

const ARTIFACT = '6ba7b810-9dad-41d1-80b4-00c04fd430c8';
const MICRO_APP = 'c6f0e1a2-1111-4222-8333-444455556666';
const appDock = (options?: Record<string, string>) =>
  new DockPointer(ViewType.APP, `artifact-${ARTIFACT}`, options);
const assetDock = (options?: Record<string, string>) =>
  new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`, options);
const ENDPOINT = '9a1c2b3d-4e5f-4a6b-8c7d-0e1f2a3b4c5d';
const endpointDock = (options?: Record<string, string>) =>
  new DockPointer(ViewType.APP, `service_endpoint-${ENDPOINT}`, options);

describe('appDockAddress', () => {
  it('reads the artifact as the address', () => {
    expect(appDockAddress(appDock())).toEqual({
      artifactId: ARTIFACT,
      microAppId: null,
      endpointId: null,
      route: null,
      runtime: null,
      options: {},
      stateKey: null,
    });
  });

  it('carries the runtime as a preference', () => {
    expect(appDockAddress(appDock({ runtime: 'served' }))?.runtime).toBe('served');
    expect(appDockAddress(appDock({ runtime: 'dev' }))?.runtime).toBe('dev');
  });

  it('ignores a runtime the viewer cannot select', () => {
    // `unbuilt` is a derived STATE, never a choice — pinning it would ask the viewer
    // for something it has no way to render.
    expect(appDockAddress(appDock({ runtime: 'unbuilt' }))?.runtime).toBeNull();
    expect(appDockAddress(appDock({ runtime: 'nonsense' }))?.runtime).toBeNull();
  });

  it('hands everything else to the app as its query string', () => {
    // An app is told what to act on through its URL and nothing else. `runtime`
    // is the exception: it addresses the VIEWER, so it must not leak into the app.
    const addr = appDockAddress(assetDock({ source: 'abc', runtime: 'served' }));
    expect(addr?.options).toEqual({ source: 'abc' });
    expect(addr?.runtime).toBe('served');
  });

  it('keeps the state key out of the app\'s input — it is the frame\'s address, not what the app acts on', () => {
    const addr = appDockAddress(assetDock({ source: 'abc', stateKey: 'k'.repeat(32) }));
    expect(addr?.options).toEqual({ source: 'abc' });
    expect(addr?.stateKey).toBe('k'.repeat(32));
  });

  it('reads a bare dev server by its endpoint', () => {
    // `flow show webapp --port N` registered an endpoint; the endpoint IS the address.
    expect(appDockAddress(endpointDock({ runtime: 'dev' }))).toEqual({
      artifactId: null,
      microAppId: null,
      endpointId: ENDPOINT,
      route: null,
      runtime: 'dev',
      options: {},
      stateKey: null,
    });
    expect(endpointDock({ runtime: 'dev' }).tabHash).toBe(`app|service_endpoint-${ENDPOINT}`);
  });

  it('keeps the runtime out of tab identity', () => {
    // So flipping dev⇄served re-points the SAME tab instead of forking one per runtime.
    expect(appDock({ runtime: 'dev' }).tabHash).toBe(appDock({ runtime: 'served' }).tabHash);
    expect(appDock().tabHash).toBe(`app|artifact-${ARTIFACT}`);
  });

  it('reads a webapp asset by its definition', () => {
    // No artifact at all: the app IS the asset on disk, so its definition is the address.
    expect(appDockAddress(assetDock())).toEqual({
      artifactId: null,
      microAppId: MICRO_APP,
      endpointId: null,
      route: null,
      runtime: null,
      options: {},
      stateKey: null,
    });
    expect(assetDock().tabHash).toBe(`app|micro_app-${MICRO_APP}`);
  });

  it('answers null rather than guessing at an app', () => {
    expect(appDockAddress(null)).toBeNull();
    expect(appDockAddress(new DockPointer(ViewType.APP))).toBeNull();
    // A pointer naming some OTHER entity is not an app address. Reading its uuid
    // as an artifact would query for a row that cannot exist and render blank.
    expect(appDockAddress(new DockPointer(ViewType.APP, `dataset-${ARTIFACT}`))).toBeNull();
  });

  it('reads the mount beside the proxy, and keeps it out of what the app is handed', () => {
    const address = appDockAddress(endpointDock({ route: 'port-5173', runtime: 'dev', source: 'abc' }));
    expect(address).toMatchObject({ endpointId: ENDPOINT, route: 'port-5173', runtime: 'dev' });
    expect(address?.options).toEqual({ source: 'abc' });
    // The root app's mount is the empty string — a mount, not an absence.
    expect(appDockAddress(endpointDock({ route: '' }))?.route).toBe('');
  });

  it('a mount addresses nothing on an artifact or a definition: what serves them is derived', () => {
    expect(appDockAddress(appDock({ route: 'x' }))?.route).toBeNull();
    expect(appDockAddress(assetDock({ route: 'x' }))?.route).toBeNull();
  });
});

describe('the tab of an app shown by what serves it', () => {
  it('keeps the mount when it is saved, so reopening the tab still names the app', () => {
    // Saved without it, the tab reopened at the proxy alone: "no running dev server" for a server that answers.
    const shown = endpointDock({ route: 'port-5173', runtime: 'dev' });
    const reopened = DockPointer.fromJSON(shown.toJSON()!);
    expect(appDockAddress(reopened)).toMatchObject({ endpointId: ENDPOINT, route: 'port-5173' });
    expect(reopened?.tabHash).toBe(shown.tabHash);
  });

  it('is one tab per mount: two servers of one placement share the proxy, not the tab', () => {
    expect(endpointDock({ route: 'port-5173' }).tabHash).not.toBe(endpointDock({ route: 'port-5174' }).tabHash);
  });
});

describe('appDockAddress on another view', () => {
  it('is null for the app editor, which names the same micro_app', () => {
    const editor = new DockPointer(ViewType.ASSETS, `editor/app/typeid/micro_app-${MICRO_APP}`);
    expect(appDockAddress(editor)).toBeNull();
  });
});
