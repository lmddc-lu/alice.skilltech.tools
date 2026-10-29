import {
  ChangeDetectionStrategy,
  Component,
  computed,
  effect,
  inject,
  input,
  output,
  signal,
  WritableSignal,
} from '@angular/core';
import { TranslatePipe } from '@ngx-translate/core';
import { ChatbotItem } from '../../../../interfaces/chatbot-i';
import { ChatbotService } from '../../../../services/chatbot/chatbot.service';
import { personaAvatarUrl } from '../../../../core/persona-avatar';
import { brandingColorStyle, defaultHeaderLogoUrl } from '../../../../core/branding-colors';

const ACCEPTED_IMAGE_MIME = ['image/png', 'image/jpeg', 'image/webp'];
const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
// Mirrors --primary-color in styles.scss, the look a chatbot gets when
// accent_color is null.
const DEFAULT_ACCENT_COLOR = '#ffbc15';
// Mirrors --header-bg in styles.scss, the header a chatbot gets when
// header_color is null.
const DEFAULT_HEADER_COLOR = '#232323';

// The branding colours, by their ChatbotUpdate field.
type BrandingColorField = 'accent_color' | 'header_color';

interface ColorFieldState {
  value: WritableSignal<string>;
  error: WritableSignal<string | null>;
  fallback: string;
}

/**
 * Appearance section of the chatbot editor: avatar, accent colour, header
 * colour and header logo, with a live preview of the chat header and a bot
 * message.
 *
 * Every change is saved as soon as it is made. The preview also reflects a
 * colour while its picker is still open, before it is saved.
 */
@Component({
  selector: 'app-chatbot-appearance',
  imports: [TranslatePipe],
  templateUrl: './chatbot-appearance.component.html',
  styleUrl: './chatbot-appearance.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ChatbotAppearanceComponent {
  private chatbotService = inject(ChatbotService);

  chatbot = input.required<ChatbotItem>();

  chatbotChange = output<ChatbotItem>();

  readonly acceptedImageTypes = ACCEPTED_IMAGE_MIME.join(',');

  avatarPreviewUrl = signal<string | null>(null);
  isUploadingAvatar = signal(false);
  avatarError = signal<string | null>(null);

  accentColorValue = signal(DEFAULT_ACCENT_COLOR);
  accentColorError = signal<string | null>(null);
  headerColorValue = signal(DEFAULT_HEADER_COLOR);
  headerColorError = signal<string | null>(null);

  private readonly colorFields: Record<BrandingColorField, ColorFieldState> = {
    accent_color: {
      value: this.accentColorValue,
      error: this.accentColorError,
      fallback: DEFAULT_ACCENT_COLOR,
    },
    header_color: {
      value: this.headerColorValue,
      error: this.headerColorError,
      fallback: DEFAULT_HEADER_COLOR,
    },
  };

  previewStyle = computed(() =>
    brandingColorStyle(this.accentColorValue(), this.headerColorValue())
  );

  headerLogoPreviewUrl = signal<string | null>(null);
  isUploadingHeaderLogo = signal(false);
  headerLogoError = signal<string | null>(null);

  hasCustomAvatar = computed(
    () => !!this.avatarPreviewUrl() || this.chatbot().branding.avatar_url !== null
  );
  effectiveAvatarUrl = computed(
    () =>
      this.avatarPreviewUrl() ??
      this.chatbot().branding.avatar_url ??
      personaAvatarUrl(this.chatbot().persona_type)
  );
  effectiveHeaderLogoUrl = computed(
    () =>
      this.headerLogoPreviewUrl() ??
      this.chatbot().branding.header_logo_url ??
      defaultHeaderLogoUrl(this.headerColorValue())
  );

  constructor() {
    // Keep the pickers in sync with the saved colours whenever the chatbot is
    // reloaded or updated by another section.
    effect(() => {
      const branding = this.chatbot().branding;
      this.accentColorValue.set(branding.accent_color ?? DEFAULT_ACCENT_COLOR);
      this.headerColorValue.set(branding.header_color ?? DEFAULT_HEADER_COLOR);
    });
  }

  onAvatarFileSelected(event: Event): void {
    const file = this.takeSelectedFile(event);
    if (!file) return;

    this.avatarError.set(null);
    const validationError = this.imageValidationError(file, 'avatar');
    if (validationError) {
      this.avatarError.set(validationError);
      return;
    }

    this.readPreview(file, (url) => this.avatarPreviewUrl.set(url));
    this.isUploadingAvatar.set(true);
    this.chatbotService.uploadAvatar(this.chatbot().id, file).subscribe({
      next: (updated) => {
        this.chatbotChange.emit(updated);
        this.avatarPreviewUrl.set(null);
        this.isUploadingAvatar.set(false);
      },
      error: (err) => {
        console.error('Error uploading avatar:', err);
        this.avatarPreviewUrl.set(null);
        this.avatarError.set('editChatbot.avatarUploadFailed');
        this.isUploadingAvatar.set(false);
      },
    });
  }

  removeAvatar(): void {
    this.avatarError.set(null);
    this.chatbotService.deleteAvatar(this.chatbot().id).subscribe({
      next: (updated) => this.chatbotChange.emit(updated),
      error: (err) => {
        console.error('Error removing avatar:', err);
        this.avatarError.set('editChatbot.avatarRemoveFailed');
      },
    });
  }

  // Fires while the picker is open; only updates the preview.
  onColorInput(field: BrandingColorField, color: string): void {
    this.colorFields[field].value.set(color);
  }

  // Fires when the picker is closed; saves the chosen colour.
  onColorChange(field: BrandingColorField, color: string): void {
    this.colorFields[field].value.set(color);
    this.saveColor(field, color);
  }

  resetColor(field: BrandingColorField): void {
    this.colorFields[field].value.set(this.colorFields[field].fallback);
    this.saveColor(field, null);
  }

  onHeaderLogoFileSelected(event: Event): void {
    const file = this.takeSelectedFile(event);
    if (!file) return;

    this.headerLogoError.set(null);
    const validationError = this.imageValidationError(file, 'headerLogo');
    if (validationError) {
      this.headerLogoError.set(validationError);
      return;
    }

    this.readPreview(file, (url) => this.headerLogoPreviewUrl.set(url));
    this.isUploadingHeaderLogo.set(true);
    this.chatbotService.uploadHeaderLogo(this.chatbot().id, file).subscribe({
      next: (updated) => {
        this.chatbotChange.emit(updated);
        this.headerLogoPreviewUrl.set(null);
        this.isUploadingHeaderLogo.set(false);
      },
      error: (err) => {
        console.error('Error uploading header logo:', err);
        this.headerLogoPreviewUrl.set(null);
        this.headerLogoError.set('editChatbot.headerLogoUploadFailed');
        this.isUploadingHeaderLogo.set(false);
      },
    });
  }

  removeHeaderLogo(): void {
    this.headerLogoError.set(null);
    this.chatbotService.deleteHeaderLogo(this.chatbot().id).subscribe({
      next: (updated) => this.chatbotChange.emit(updated),
      error: (err) => {
        console.error('Error removing header logo:', err);
        this.headerLogoError.set('editChatbot.headerLogoRemoveFailed');
      },
    });
  }

  private saveColor(field: BrandingColorField, color: string | null): void {
    const { value, error, fallback } = this.colorFields[field];
    error.set(null);
    this.chatbotService
      .updateChatbot(this.chatbot().id, { [field]: color })
      .subscribe({
        next: (updated) => this.chatbotChange.emit(updated),
        error: (err) => {
          console.error('Error saving branding color:', { field, color, err });
          value.set(this.chatbot().branding[field] ?? fallback);
          error.set('editChatbot.brandingSaveFailed');
        },
      });
  }

  // Returns the picked file and clears the input so picking the same file
  // again still fires a change event.
  private takeSelectedFile(event: Event): File | null {
    const input = event.target as HTMLInputElement;
    const file = input.files?.[0] ?? null;
    input.value = '';
    return file;
  }

  private imageValidationError(
    file: File,
    keyPrefix: 'avatar' | 'headerLogo'
  ): string | null {
    if (!ACCEPTED_IMAGE_MIME.includes(file.type)) {
      return `editChatbot.${keyPrefix}InvalidType`;
    }
    if (file.size > MAX_IMAGE_BYTES) {
      return `editChatbot.${keyPrefix}TooLarge`;
    }
    return null;
  }

  private readPreview(file: File, onLoad: (url: string) => void): void {
    const reader = new FileReader();
    reader.onload = () => onLoad(reader.result as string);
    reader.readAsDataURL(file);
  }
}
