import {
  InvalidBrandingColorError,
  brandingColorStyle,
  defaultHeaderLogoUrl,
  readableTextOn,
} from './branding-colors';

describe('branding colours', () => {
  it('puts dark text on light colours and white text on dark ones', () => {
    expect(readableTextOn('#ffbc15')).toBe('#232323');
    expect(readableTextOn('#c01c28')).toBe('#ffffff');
    expect(readableTextOn('#1e3a8a')).toBe('#ffffff');
  });

  it('keeps the stylesheet defaults without colours', () => {
    expect(brandingColorStyle(null, null)).toEqual({});
  });

  it('sets the accent and header properties with readable text on each', () => {
    expect(brandingColorStyle('#c01c28', '#f5f5f5')).toEqual({
      '--primary-color': '#c01c28',
      '--primary-hover': 'color-mix(in srgb, #c01c28 85%, white)',
      '--on-primary': '#ffffff',
      '--header-bg': '#f5f5f5',
      '--on-header': '#232323',
    });
  });

  it('picks the black-lettered logo only on light headers', () => {
    expect(defaultHeaderLogoUrl(null)).toBe('/icons/alice_logo.svg');
    expect(defaultHeaderLogoUrl('#1e3a8a')).toBe('/icons/alice_logo.svg');
    expect(defaultHeaderLogoUrl('#f2efe6')).toBe('/icons/alice_logo2.svg');
  });

  it('refuses a colour that is not #rrggbb', () => {
    expect(() => readableTextOn('red')).toThrowError(InvalidBrandingColorError);
  });
});
