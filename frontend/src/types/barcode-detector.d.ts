// Ambient types for the parts of the Shape Detection API's BarcodeDetector
// that QRScanner uses. TypeScript's DOM lib does not ship these yet, and the
// API exists only in some browsers, so callers must still feature-check
// ('BarcodeDetector' in window) before constructing one.
// https://wicg.github.io/shape-detection-api/#barcode-detection-api
//
// This file has no imports or exports on purpose: that keeps it a global
// script, so the declarations below are visible everywhere.

type BarcodeFormat =
  | 'aztec'
  | 'code_128'
  | 'code_39'
  | 'code_93'
  | 'codabar'
  | 'data_matrix'
  | 'ean_13'
  | 'ean_8'
  | 'itf'
  | 'pdf417'
  | 'qr_code'
  | 'upc_a'
  | 'upc_e'
  | 'unknown';

interface BarcodeDetectorOptions {
  formats?: BarcodeFormat[];
}

interface DetectedBarcode {
  boundingBox: DOMRectReadOnly;
  cornerPoints: ReadonlyArray<{ x: number; y: number }>;
  format: BarcodeFormat;
  rawValue: string;
}

interface BarcodeDetector {
  detect(image: ImageBitmapSource): Promise<DetectedBarcode[]>;
}

// eslint-disable-next-line no-var -- a global constructor declaration must be var in a .d.ts
declare var BarcodeDetector: {
  prototype: BarcodeDetector;
  new (options?: BarcodeDetectorOptions): BarcodeDetector;
  getSupportedFormats(): Promise<BarcodeFormat[]>;
};
