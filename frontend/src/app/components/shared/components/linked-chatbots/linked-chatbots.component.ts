import {
  ChangeDetectionStrategy,
  Component,
  computed,
  input,
} from '@angular/core';
import { RouterLink } from '@angular/router';
import { TranslatePipe } from '@ngx-translate/core';
import { LinkedChatbotInfo } from '../../../../interfaces/library-i';

// Pills shown before the rest collapse into a "+N" pill.
const MAX_VISIBLE = 3;

// Chatbots a library item is linked to, one pill each, opening the chatbot.
@Component({
  selector: 'app-linked-chatbots',
  imports: [RouterLink, TranslatePipe],
  changeDetection: ChangeDetectionStrategy.OnPush,
  templateUrl: './linked-chatbots.component.html',
  styleUrl: './linked-chatbots.component.scss',
})
export class LinkedChatbotsComponent {
  chatbots = input.required<LinkedChatbotInfo[]>();

  visible = computed(() => this.chatbots().slice(0, MAX_VISIBLE));
  hidden = computed(() => this.chatbots().slice(MAX_VISIBLE));
  hiddenNames = computed(() =>
    this.hidden()
      .map((chatbot) => chatbot.name)
      .join(', ')
  );
}
