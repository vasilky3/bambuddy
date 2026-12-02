/**
 * Z-offset correction in the Edit Printer dialog.
 *
 * Added to the file's G29.1 Z. An empty field sends null, which leaves the
 * sliced value. Values are rounded to three decimal places and kept within ±0.1 mm.
 */

import { describe, it, expect, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../utils';
import { PrintersPage } from '../../pages/PrintersPage';
import { http, HttpResponse } from 'msw';
import { server } from '../mocks/server';

const basePrinter = {
  id: 1,
  name: 'X1 Carbon',
  ip_address: '192.168.1.100',
  serial_number: '00M09A350100001',
  access_code: '12345678',
  model: 'X1C',
  enabled: true,
  nozzle_diameter: 0.4,
  nozzle_type: 'hardened_steel',
  location: null,
  auto_archive: true,
  is_active: true,
  wear_cost_per_hour: null as number | null,
  z_offset_correction: null as number | null,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
};

const mockStatus = {
  connected: true,
  state: 'IDLE',
  progress: 0,
  layer_num: 0,
  total_layers: 0,
  temperatures: { nozzle: 25, bed: 25, chamber: 25 },
  remaining_time: 0,
  filename: null,
  wifi_signal: -50,
  vt_tray: [],
};

let saved: Record<string, unknown> | null = null;

function mockPrinter(printer: typeof basePrinter) {
  server.use(
    http.get('/api/v1/printers/', () => HttpResponse.json([printer])),
    http.get('/api/v1/printers/:id/status', () => HttpResponse.json(mockStatus)),
    http.get('/api/v1/queue/', () => HttpResponse.json([])),
    http.post('/api/v1/printers/diagnostic', () =>
      HttpResponse.json({ printer_id: null, ip_address: printer.ip_address, overall: 'ok', checks: [] }),
    ),
    http.patch('/api/v1/printers/:id', async ({ request }) => {
      saved = (await request.json()) as Record<string, unknown>;
      return HttpResponse.json({ ...printer, ...saved });
    }),
  );
}

async function openEditModal() {
  render(<PrintersPage />);
  await waitFor(() => expect(screen.getByText('X1 Carbon')).toBeInTheDocument());
  const menuBtn = [...document.querySelectorAll('button')].find((b) =>
    b.querySelector('.lucide-ellipsis-vertical'),
  )!;
  await userEvent.click(menuBtn);
  await userEvent.click(await screen.findByRole('button', { name: /^edit$/i }));
  await screen.findByText('Edit Printer');
}

function zOffsetField() {
  return screen.getByLabelText('Z-offset correction');
}

async function replaceZOffset(value: string) {
  const field = zOffsetField();
  await userEvent.clear(field);
  if (value) await userEvent.type(field, value);
}

describe('EditPrinterModal Z-offset correction', () => {
  beforeEach(() => {
    saved = null;
  });

  it('is labeled Z-offset correction and sends a typed value to three decimals', async () => {
    mockPrinter(basePrinter);
    await openEditModal();

    expect(
      screen.getByText(/Added to the file's G29.1 Z to correct this printer's Z homing. Leave empty to leave the sliced value/i),
    ).toBeInTheDocument();
    const field = zOffsetField();
    expect(field).toHaveAttribute('type', 'number');
    expect(field).toHaveAttribute('step', '0.005');
    expect(field).toHaveAttribute('min', '-0.1');
    expect(field).toHaveAttribute('max', '0.1');

    await replaceZOffset('0.013');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(saved).not.toBeNull());
    expect(saved!.z_offset_correction).toBe(0.013);
  });

  it('rounds 0.0136 to 0.014', async () => {
    mockPrinter(basePrinter);
    await openEditModal();

    await replaceZOffset('0.0136');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(saved).not.toBeNull());
    expect(saved!.z_offset_correction).toBe(0.014);
  });

  it('saves the limits 0.1 and -0.1', async () => {
    mockPrinter(basePrinter);
    await openEditModal();
    await replaceZOffset('0.1');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    await waitFor(() => expect(saved?.z_offset_correction).toBe(0.1));
  });

  it('saves -0.1', async () => {
    mockPrinter(basePrinter);
    await openEditModal();
    await replaceZOffset('-0.1');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    await waitFor(() => expect(saved?.z_offset_correction).toBe(-0.1));
  });

  it('does not save a value past 0.1', async () => {
    mockPrinter(basePrinter);
    await openEditModal();

    await replaceZOffset('0.2');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    expect(zOffsetField()).toBeInvalid();
    expect(saved).toBeNull();

    await replaceZOffset('-0.101');
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));
    expect(zOffsetField()).toBeInvalid();
    expect(saved).toBeNull();
  });

  it('sends null when the field is cleared', async () => {
    mockPrinter({ ...basePrinter, z_offset_correction: 0.04 });
    await openEditModal();

    expect(zOffsetField()).toHaveValue(0.04);
    await userEvent.clear(zOffsetField());
    await userEvent.click(screen.getByRole('button', { name: /save changes/i }));

    await waitFor(() => expect(saved).not.toBeNull());
    expect(saved!.z_offset_correction).toBeNull();
  });
});
