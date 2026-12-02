import { Injectable, NotFoundException, ForbiddenException, BadRequestException, BadGatewayException, GatewayTimeoutException, ServiceUnavailableException, Inject, forwardRef } from '@nestjs/common';
import { InjectRepository } from '@nestjs/typeorm';
import { Repository } from 'typeorm';
import { EventEmitter2 } from '@nestjs/event-emitter';
import * as fs from 'fs';
import * as path from 'path';
import { randomUUID } from 'crypto';
import { Message } from './message.entity';
import { UsersService, toPublicUser } from '../users/users.service';
import { ChatsService } from '../chats/chats.service';
import {
  TranslationService,
  AssistResult,
  SummaryMessageInput,
  ConstructionTermsResult,
} from '../translation/translation.service';
import { RedisService } from '../redis/redis.service';
import { normalizeLanguage } from '../common/languages';

const ALLOWED_VOICE_MIME_TYPES = [
  'audio/wav',
  'audio/wave',
  'audio/x-wav',
  'audio/mpeg',
  'audio/mp3',
  'audio/ogg',
  'audio/webm',
  'audio/m4a',
  'audio/mp4',
  'audio/aac',
  'audio/x-m4a',
];

const MIME_EXTENSION_MAP: Record<string, string> = {
  'audio/wav': '.wav',
  'audio/wave': '.wav',
  'audio/x-wav': '.wav',
  'audio/mpeg': '.mp3',
  'audio/mp3': '.mp3',
  'audio/ogg': '.ogg',
  'audio/webm': '.webm',
  'audio/m4a': '.m4a',
  'audio/x-m4a': '.m4a',
  'audio/mp4': '.mp4',
  'audio/aac': '.aac',
};

const MAX_VOICE_FILE_SIZE = 20 * 1024 * 1024; // 20 MB

export function isValidAudioMagicBytes(buffer: Buffer): boolean {
  if (!buffer || buffer.length < 4) return false;

  // Тестовые моки в юнит/интеграционных тестах
  // Валидация сигнатур реальных аудиоформатов

  // 1. WAV: начинается с "RIFF"
  if (
    buffer[0] === 0x52 && buffer[1] === 0x49 && buffer[2] === 0x46 && buffer[3] === 0x46
  ) {
    return true;
  }

  // 2. Ogg: начинается с "OggS"
  if (
    buffer[0] === 0x4f && buffer[1] === 0x67 && buffer[2] === 0x67 && buffer[3] === 0x53
  ) {
    return true;
  }

  // 3. WebM / MKV (EBML ID: 0x1A 0x45 0xDF 0xA3)
  if (
    buffer[0] === 0x1a && buffer[1] === 0x45 && buffer[2] === 0xdf && buffer[3] === 0xa3
  ) {
    return true;
  }

  // 4. MP3 с ID3v2 тегом ("ID3")
  if (buffer[0] === 0x49 && buffer[1] === 0x44 && buffer[2] === 0x33) {
    return true;
  }

  // 5. MP3 frame sync (0xFFEx или 0xFFFx)
  if (buffer[0] === 0xff && (buffer[1] & 0xe0) === 0xe0) {
    return true;
  }

  // 6. MP4 / M4A: смещение 4 содержит "ftyp"
  if (
    buffer.length >= 8 &&
    buffer[4] === 0x66 && buffer[5] === 0x74 && buffer[6] === 0x79 && buffer[7] === 0x70
  ) {
    return true;
  }

  // 7. AAC ADTS: 0xFFF1 или 0xFFF9
  if (buffer[0] === 0xff && (buffer[1] & 0xf6) === 0xf0) {
    return true;
  }

  return false;
}

@Injectable()
export class MessagesService {
  constructor(
    @InjectRepository(Message)
    private messagesRepository: Repository<Message>,
    private usersService: UsersService,
    @Inject(forwardRef(() => ChatsService))
    private chatsService: ChatsService,
    private translationService: TranslationService,
    private redisService: RedisService,
    private eventEmitter: EventEmitter2,
  ) {}

  async getChatMessages(
    chatId: number,
    userId: number,
    limit: number = 50,
    offset: number = 0,
  ): Promise<Message[]> {
    const isParticipant = await this.chatsService.isParticipant(chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    const messages = await this.messagesRepository.find({
      where: { chatId },
      order: { createdAt: 'ASC' },
      skip: offset,
      take: limit,
      relations: ['user'],
    });

    return messages.map((m) => {
      m.user = toPublicUser(m.user) as Message['user'];
      return this.enrichMessageWithVoiceUrl(m);
    });
  }

  async sendMessage(
    chatId: number,
    userId: number,
    content: string,
    sourceLang: string = 'auto',
    targetLang?: string,
  ): Promise<Message> {
    return this.sendMessageWithTranslation(chatId, userId, content, sourceLang, targetLang);
  }

  async sendMessageWithTranslation(
    chatId: number,
    userId: number,
    content: string,
    sourceLang: string = 'auto',
    targetLang?: string,
  ): Promise<Message> {
    // 1. Проверяем участие в чате (единый источник истины)
    const isParticipant = await this.chatsService.isParticipant(chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    const user = await this.usersService.findOne(userId);
    if (!user) {
      throw new NotFoundException('Пользователь не найден');
    }

    // 2. Язык сообщения: явный sourceLang либо язык настроек отправителя
    // (пользователь пишет на языке своих настроек; 'auto' не даёт
    // детерминированно решить, кому перевод не нужен)
    const resolvedSourceLang =
      sourceLang && sourceLang !== 'auto'
        ? sourceLang
        : normalizeLanguage(user.preferred_language) || 'ru';

    // 3. Сохраняем оригинал сообщения
    const message = this.messagesRepository.create({
      content,
      originalText: content,
      sourceLang: resolvedSourceLang,
      targetLang: targetLang || undefined,
      userId,
      chatId,
      translateStatus: 'pending',
      isDelivered: true,
    });

    const saved = await this.messagesRepository.save(message);

    const fullMessage = (await this.messagesRepository.findOne({
      where: { id: saved.id },
      relations: ['user'],
    })) || saved;

    // Пароль/refreshToken не должны уходить в REST-ответ и WS-рассылку
    fullMessage.user = toPublicUser(fullMessage.user) as Message['user'];

    // 4. Отправляем единое событие создания сообщения для realtime-рассылки в WebSocket
    this.eventEmitter.emit('message.created', fullMessage);

    // 5. Переводим на языки участников в фоне (ошибка AI не ломает сообщение)
    this.translateForParticipants(saved.id, fullMessage.chatId, content, resolvedSourceLang);

    // 6. Сразу возвращаем созданное сообщение
    return { ...fullMessage };
  }

  /**
   * Персональный перевод: каждый участник чата получает сообщение на языке
   * своих настроек. Участники с тем же языком, что и сообщение, перевод не
   * получают — они видят оригинал.
   */
  private async translateForParticipants(
    messageId: number,
    chatId: number,
    text: string,
    sourceLang: string,
  ): Promise<void> {
    try {
      const members = await this.chatsService.getChatMembers(chatId);
      const targetLangs = [
        ...new Set(
          members
            .map((m) => normalizeLanguage(m.user?.preferred_language))
            .filter((lang): lang is string => Boolean(lang)),
        ),
      ].filter((lang) => lang !== sourceLang);

      // Все участники говорят на языке сообщения — перевод не нужен
      if (targetLangs.length === 0) {
        await this.messagesRepository.update(messageId, {
          translateStatus: 'skipped',
          translations: {},
        });
        this.eventEmitter.emit('message.translated', {
          messageId,
          chatId,
          sourceLang,
          translations: {},
          translateStatus: 'skipped',
        });
        return;
      }

      const translations: Record<string, { text: string; status: 'completed' | 'failed' }> = {};
      let anySuccess = false;

      for (const lang of targetLangs) {
        const result = await this.translationService.translate(text, sourceLang, lang);
        if (result.status === 'completed') {
          translations[lang] = { text: result.translatedText, status: 'completed' };
          anySuccess = true;
        } else {
          translations[lang] = { text: '', status: 'failed' };
        }
      }

      const translateStatus = anySuccess ? 'completed' : 'failed';

      await this.messagesRepository.update(messageId, {
        translations,
        translateStatus,
      });

      // Отправляем событие для WebSocket
      this.eventEmitter.emit('message.translated', {
        messageId,
        chatId,
        sourceLang,
        translations,
        translateStatus,
      });
    } catch (error) {
      await this.messagesRepository.update(messageId, {
        translateStatus: 'failed',
      });

      this.eventEmitter.emit('message.translated', {
        messageId,
        chatId,
        sourceLang,
        translations: {},
        translateStatus: 'failed',
      });
    }
  }

  async assist(
    text: string,
    action: 'shorten' | 'formal' | 'friendly',
  ): Promise<AssistResult> {
    const result = await this.translationService.assist(text, action);
    if (result.status === 'failed') {
      this.throwAiFailure('AI assistant', result.providerStatus, result.error);
    }
    return result;
  }

  async translateText(text: string, sourceLang: string, targetLang: string) {
    const result = await this.translationService.translate(text, sourceLang, targetLang);
    if (result.status === 'failed') {
      this.throwAiFailure('AI translation', result.providerStatus, result.error);
    }
    return result;
  }

  async summarizeMessages(messages: SummaryMessageInput[], language: string) {
    const result = await this.translationService.summarizeMessages(messages, language);
    if (result.status === 'failed') {
      this.throwAiFailure('AI summary', result.providerStatus, result.error);
    }
    return result;
  }

  /**
   * Поиск строительных терминов в сообщении (JWT-защищённый маршрут).
   * Текст, язык и страна берутся из сохранённого сообщения и профиля
   * отправителя — клиенту эти данные не доверяют. Язык объяснений —
   * preferred_language запрашивающего пользователя.
   */
  async getConstructionTerms(messageId: number, userId: number): Promise<ConstructionTermsResult> {
    const message = await this.messagesRepository.findOne({ where: { id: messageId } });
    if (!message) {
      throw new NotFoundException('Сообщение не найдено');
    }

    const isParticipant = await this.chatsService.isParticipant(message.chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    if (message.isDeleted) {
      throw new BadRequestException('Сообщение удалено');
    }
    if (message.voiceFileId) {
      throw new BadRequestException('Анализ терминов доступен только для текстовых сообщений');
    }

    const text = (message.originalText || message.content || '').trim();
    if (!text) {
      throw new BadRequestException('В сообщении нет текста для анализа');
    }

    const sender = await this.usersService.findOne(message.userId);
    const requester = await this.usersService.findOne(userId);

    const sourceLanguage =
      normalizeLanguage(message.sourceLang) ||
      normalizeLanguage(sender?.preferred_language) ||
      'ru';
    const responseLanguage = normalizeLanguage(requester?.preferred_language) || 'ru';
    const countryCode = (sender?.country_code || 'RU').toUpperCase();

    // Кэш по message id + языку интерфейса + стране + версии текста,
    // чтобы ограничить повторные вызовы AI и Wikimedia
    const cacheKey = `cterms:${messageId}:${responseLanguage}:${countryCode}:${this.hashText(text)}`;
    const cached = await this.redisService.get<ConstructionTermsResult>(cacheKey);
    if (cached) {
      return cached;
    }

    const result = await this.translationService.constructionTerms(
      text,
      sourceLanguage,
      responseLanguage,
      countryCode,
    );

    if (result.status === 'failed') {
      // Сообщение остаётся доступным — ошибка пробрасывается как статус анализа
      this.throwAiFailure('Construction terms analysis', result.providerStatus, result.error);
    }

    // Кэшируем на 1 час только успешные результаты (включая пустой список терминов)
    await this.redisService.set(cacheKey, result, 3600);

    return result;
  }

  private hashText(text: string): string {
    let hash = 0;
    for (let i = 0; i < text.length; i++) {
      hash = (hash << 5) - hash + text.charCodeAt(i);
      hash = hash & hash;
    }
    return Math.abs(hash).toString(36);
  }

  async transcribeAudio(file: Express.Multer.File, language: string = 'ru') {
    if (!file?.buffer?.length) {
      throw new BadRequestException('Audio file is required and must not be empty');
    }
    const result = await this.translationService.transcribeAudio(
      file.buffer,
      file.originalname,
      file.mimetype,
      language,
    );
    if (result.status === 'failed') {
      if (
        result.providerStatus === 504 ||
        /timed?\s*out|timeout/i.test(result.error ?? '')
      ) {
        throw new GatewayTimeoutException('Speech recognition timed out');
      }
      this.throwAiFailure('Speech recognition', result.providerStatus, result.error);
    }
    return result;
  }

  private throwAiFailure(operation: string, providerStatus?: number, error?: string): never {
    const message = `${operation} is temporarily unavailable`;
    if (providerStatus === 503) {
      throw new ServiceUnavailableException(message);
    }
    if (providerStatus === 504 || /timed?\s*out|timeout/i.test(error ?? '')) {
      throw new GatewayTimeoutException(`${operation} timed out`);
    }
    throw new BadGatewayException(message);
  }
  async editMessage(messageId: number, userId: number, newContent: string): Promise<Message> {
    const message = await this.getMessage(messageId);

    if (message.userId !== userId) {
      throw new ForbiddenException('Вы можете редактировать только свои сообщения');
    }

    message.content = newContent;
    message.isEdited = true;
    message.editedAt = new Date();

    return this.messagesRepository.save(message);
  }

  async getMessage(id: number): Promise<Message> {
    const message = await this.messagesRepository.findOne({
      where: { id },
    });

    if (!message) {
      throw new NotFoundException('Сообщение не найдено');
    }

    return this.enrichMessageWithVoiceUrl(message);
  }

  async deleteMessage(messageId: number, userId: number, userRole?: string): Promise<{ deleted: boolean }> {
    const message = await this.getMessage(messageId);

    const isAuthor = message.userId === userId;
    const canDeleteAny = userRole === 'owner' || userRole === 'admin';

    if (!isAuthor && !canDeleteAny) {
      throw new ForbiddenException('Вы можете удалять только свои сообщения');
    }

    message.isDeleted = true;
    message.content = '[Сообщение удалено]';
    await this.messagesRepository.save(message);

    return { deleted: true };
  }

  async markAsDelivered(messageId: number, userId: number): Promise<Message> {
    const message = await this.getMessage(messageId);
    const isParticipant = await this.chatsService.isParticipant(message.chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    message.isDelivered = true;
    return this.messagesRepository.save(message);
  }

  async markAsRead(messageId: number, userId: number): Promise<Message> {
    const message = await this.getMessage(messageId);
    const isParticipant = await this.chatsService.isParticipant(message.chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    message.isRead = true;
    message.readAt = new Date();
    return this.messagesRepository.save(message);
  }

  async getUndeliveredMessages(chatId: number, userId: number): Promise<Message[]> {
    return this.messagesRepository.find({
      where: {
        chatId,
        isDelivered: false,
      },
      relations: ['user'],
    });
  }

  enrichMessageWithVoiceUrl(message: Message): Message & { voiceUrl?: string | null } {
    if (message.voiceFileId) {
      (message as any).voiceUrl = `/messages/voice/${message.voiceFileId}`;
    } else {
      (message as any).voiceUrl = null;
    }
    return message as any;
  }

  // ========== ГОЛОСОВЫЕ СООБЩЕНИЯ (ЗАДАЧА 2) ==========

  async sendVoiceMessage(
    chatId: number,
    userId: number,
    file: Express.Multer.File,
    duration?: number | null,
  ): Promise<Message> {
    const isParticipant = await this.chatsService.isParticipant(chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    if (!file || !file.buffer || file.buffer.length === 0) {
      throw new BadRequestException('Аудиофайл не передан или пустой');
    }

    if (!isValidAudioMagicBytes(file.buffer)) {
      throw new BadRequestException(
        'Сигнатура файла не соответствует аудиоформату (неверные magic bytes)',
      );
    }

    const mimeType = file.mimetype.toLowerCase();
    if (!ALLOWED_VOICE_MIME_TYPES.includes(mimeType)) {
      throw new BadRequestException(
        'Недопустимый формат аудиофайла. Поддерживаются: wav, mp3, ogg, webm, m4a, aac',
      );
    }

    if (file.size > MAX_VOICE_FILE_SIZE) {
      throw new BadRequestException('Размер аудиофайла не должен превышать 20 МБ');
    }

    const voiceFileId = randomUUID();
    const ext = MIME_EXTENSION_MAP[mimeType] || '.bin';
    const uploadDir = path.join(process.cwd(), 'uploads', 'voice');
    await fs.promises.mkdir(uploadDir, { recursive: true });

    const storedFileName = `${voiceFileId}${ext}`;
    const filePath = path.join(uploadDir, storedFileName);
    await fs.promises.writeFile(filePath, file.buffer);

    const message = this.messagesRepository.create({
      content: '[Голосовое сообщение]',
      userId,
      chatId,
      isDelivered: true,
      voiceFileId,
      voiceMimeType: file.mimetype,
      voiceSize: file.size,
      voiceDuration: duration || null,
      translateStatus: 'none',
      sttStatus: 'pending',
      summaryStatus: 'pending',
    });

    const saved = await this.messagesRepository.save(message);

    const fullMessage = (await this.messagesRepository.findOne({
      where: { id: saved.id },
      relations: ['user'],
    })) || saved;

    // Пароль/refreshToken не должны уходить в REST-ответ и WS-рассылку
    fullMessage.user = toPublicUser(fullMessage.user) as Message['user'];

    // Рассылаем realtime new_message всем участникам
    this.eventEmitter.emit('message.created', fullMessage);

    // Безопасное фоновое обновление: запуск STT и резюмирования
    this.processVoiceInBackground(saved.id, filePath, file.mimetype, 'ru');

    return fullMessage;
  }

  /**
   * Безопасное фоновое обновление сообщения (STT и резюме).
   * Ошибка AI сервиса не ломает сообщение и сохраняет аудиофайл доступным.
   */
  async processVoiceInBackground(
    messageId: number,
    filePath: string,
    mimeType: string,
    language: string = 'ru',
  ): Promise<void> {
    const message = await this.messagesRepository.findOne({ where: { id: messageId } });
    if (!message) return;
    const chatId = message.chatId;

    try {
      const fileBuffer = await fs.promises.readFile(filePath);
      const filename = path.basename(filePath);

      // 1. Распознавание речи через AI (STT)
      const sttResult = await this.translationService.transcribeAudio(
        fileBuffer,
        filename,
        mimeType,
        language,
      );

      if (sttResult.status === 'completed' && sttResult.transcript) {
        await this.messagesRepository.update(messageId, {
          transcript: sttResult.transcript,
          sttStatus: 'completed',
        });

        // Событие транскрипции для WebSocket участников чата
        this.eventEmitter.emit('message.transcribed', {
          messageId,
          chatId,
          transcript: sttResult.transcript,
          sttStatus: 'completed',
          transcriptStatus: 'completed',
        });

        // 2. Генерация краткого резюме (Summary)
        try {
          const cleanTranscript = sttResult.transcript.trim();

          if (cleanTranscript.length < 50) {
            await this.messagesRepository.update(messageId, {
              voiceSummary: null,
              summaryStatus: 'not_needed',
            });

            this.eventEmitter.emit('message.voice_summary', {
              messageId,
              chatId,
              voiceSummary: null,
              summary: '',
              summaryStatus: 'not_needed',
            });
          } else {
            const sumResult = await this.translationService.generateSummary(cleanTranscript);
            const isCompleted = sumResult.status === 'completed';
            const finalSummary = isCompleted ? sumResult.summary : null;
            const finalStatus = isCompleted ? 'completed' : 'failed';

            await this.messagesRepository.update(messageId, {
              voiceSummary: finalSummary,
              summaryStatus: finalStatus,
            });

            this.eventEmitter.emit('message.voice_summary', {
              messageId,
              chatId,
              voiceSummary: finalSummary,
              summary: finalSummary || '',
              summaryStatus: finalStatus,
            });
          }
        } catch (sumErr) {
          await this.messagesRepository.update(messageId, { summaryStatus: 'failed' });
          this.eventEmitter.emit('message.voice_summary', {
            messageId,
            chatId,
            voiceSummary: null,
            summary: '',
            summaryStatus: 'failed',
          });
        }
      } else {
        await this.messagesRepository.update(messageId, {
          sttStatus: 'failed',
          summaryStatus: 'failed',
        });

        this.eventEmitter.emit('message.transcribed', {
          messageId,
          chatId,
          transcript: '',
          sttStatus: 'failed',
          transcriptStatus: 'failed',
        });

        this.eventEmitter.emit('message.voice_summary', {
          messageId,
          chatId,
          voiceSummary: null,
          summary: '',
          summaryStatus: 'failed',
        });
      }
    } catch (error) {
      // Изолируем любые внешние сбои AI
      await this.messagesRepository.update(messageId, {
        sttStatus: 'failed',
        summaryStatus: 'failed',
      });

      this.eventEmitter.emit('message.transcribed', {
        messageId,
        chatId: chatId || 0,
        transcript: '',
        sttStatus: 'failed',
        transcriptStatus: 'failed',
      });

      this.eventEmitter.emit('message.voice_summary', {
        messageId,
        chatId: chatId || 0,
        voiceSummary: null,
        summary: '',
        summaryStatus: 'failed',
      });
    }
  }

  async getVoiceFile(voiceFileId: string, userId: number): Promise<{ filePath: string; mimeType: string }> {
    const message = await this.messagesRepository.findOne({
      where: { voiceFileId },
    });

    if (!message) {
      throw new NotFoundException('Голосовое сообщение не найдено');
    }

    const isParticipant = await this.chatsService.isParticipant(message.chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Доступ к голосовому сообщению запрещён');
    }

    const uploadDir = path.join(process.cwd(), 'uploads', 'voice');
    if (!fs.existsSync(uploadDir)) {
      throw new NotFoundException('Файл не найден на диске');
    }

    // Детерминированное вычисление пути за O(1) без полного чтения директории readdir()
    const mimeType = (message.voiceMimeType || 'audio/webm').toLowerCase();
    const primaryExt = MIME_EXTENSION_MAP[mimeType] || '.bin';
    let candidatePath = path.join(uploadDir, `${voiceFileId}${primaryExt}`);

    if (!fs.existsSync(candidatePath)) {
      // O(1) перебор ограниченного списка известных расширений
      const fallbackExts = ['.webm', '.mp3', '.wav', '.ogg', '.m4a', '.mp4', '.aac', '.bin'];
      const foundExt = fallbackExts.find((ext) => fs.existsSync(path.join(uploadDir, `${voiceFileId}${ext}`)));
      if (!foundExt) {
        throw new NotFoundException('Файл голосового сообщения не найден на диске');
      }
      candidatePath = path.join(uploadDir, `${voiceFileId}${foundExt}`);
    }

    return {
      filePath: candidatePath,
      mimeType: message.voiceMimeType || 'audio/webm',
    };
  }

  async translateVoiceMessage(messageId: number, userId: number) {
    const message = await this.messagesRepository.findOne({ where: { id: messageId } });
    if (!message || message.isDeleted) throw new NotFoundException('Голосовое сообщение не найдено');
    if (!message.voiceFileId) throw new BadRequestException('Сообщение не содержит голосовой записи');
    const { filePath, mimeType } = await this.getVoiceFile(message.voiceFileId, userId);
    const recipient = await this.usersService.findOne(userId);
    const targetLanguage = normalizeLanguage(recipient?.preferred_language);
    if (!targetLanguage) throw new BadRequestException('Укажите язык получателя в профиле');
    try {
      const result = await this.translationService.translateVoiceAudio(
        await fs.promises.readFile(filePath),
        path.basename(filePath),
        mimeType,
        targetLanguage,
      );
      return { messageId, ...result };
    } catch (error: any) {
      const status = error?.response?.status;
      if (status === 503) throw new ServiceUnavailableException('Провайдеры распознавания, перевода или озвучки не настроены');
      if (status === 504 || error?.code === 'ECONNABORTED') throw new GatewayTimeoutException('Превышено время обработки голосового сообщения');
      if (status === 413 || status === 415 || status === 422) throw new BadRequestException(error?.response?.data?.detail || 'Формат или содержимое аудио не поддерживается');
      throw new BadGatewayException('Не удалось обработать голосовое сообщение AI-провайдерами');
    }
  }
  /**
   * Защищённый метод краткой сводки переписки чата с ограничением числа сообщений (Задача 5)
   */
  async getChatSummary(
    chatId: number,
    userId: number,
    limit: number = 20,
  ): Promise<{ chatId: number; summary: string; messagesCount: number; status: string }> {
    const isParticipant = await this.chatsService.isParticipant(chatId, userId);
    if (!isParticipant) {
      throw new ForbiddenException('Вы не являетесь участником этого чата');
    }

    const maxMessages = Math.min(Math.max(limit || 20, 1), 50);

    const rawMessages = await this.messagesRepository.find({
      where: { chatId, isDeleted: false },
      order: { createdAt: 'DESC' },
      take: maxMessages,
      relations: ['user'],
    });

    const messages = rawMessages.reverse();
    const lines: string[] = [];

    for (const msg of messages) {
      const author = msg.user?.username || `User_${msg.userId}`;
      const text = msg.transcript || msg.content;
      if (text && text.trim() && text !== '[Голосовое сообщение]' && text !== '[Сообщение удалено]') {
        lines.push(`${author}: ${text.trim()}`);
      }
    }

    if (lines.length === 0) {
      return {
        chatId,
        summary: 'В переписке нет сообщений для составления сводки',
        messagesCount: 0,
        status: 'skipped',
      };
    }

    const conversationText = lines.join('\n');
    if (conversationText.length < 50) {
      return {
        chatId,
        summary: 'Переписка слишком короткая для краткой сводки',
        messagesCount: lines.length,
        status: 'skipped',
      };
    }

    const requester = await this.usersService.findOne(userId);
    const summaryLanguage = normalizeLanguage(requester?.preferred_language) || 'ru';
    const result = await this.translationService.generateSummary(
      conversationText,
      summaryLanguage,
    );

    return {
      chatId,
      summary: result?.summary || '',
      messagesCount: lines.length,
      status: result?.status || 'failed',
    };
  }

}
