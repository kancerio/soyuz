import { INestApplication, ValidationPipe } from '@nestjs/common';
import { Test, TestingModule } from '@nestjs/testing';
import request from 'supertest';
import { App } from 'supertest/types';
import { randomUUID } from 'crypto';
import { AppModule } from './../src/app.module';

const enabled = process.env.E2E_TESTS === 'true';
const databaseName = process.env.DB_DATABASE ?? '';

if (enabled && !databaseName.toLowerCase().endsWith('_test')) {
  throw new Error('Backend E2E tests require DB_DATABASE to end with _test');
}

const e2eDescribe = enabled ? describe : describe.skip;

e2eDescribe('Backend HTTP E2E', () => {
  let app: INestApplication<App>;
  let accessToken: string;
  let secondAccessToken: string;
  let userId: number;
  let secondUserId: number;
  let chatId: number;
  let firstEmail: string;
  let firstPassword: string;

  beforeAll(async () => {
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    }).compile();

    app = moduleFixture.createNestApplication();
    app.useGlobalPipes(
      new ValidationPipe({
        whitelist: true,
        forbidNonWhitelisted: true,
        transform: true,
      }),
    );
    await app.init();

    const suffix = randomUUID().replace(/-/g, '').slice(0, 10);
    firstEmail = `e2e-${suffix}@example.test`;
    firstPassword = 'e2e-password-123';
    const secondEmail = `e2e-second-${suffix}@example.test`;

    const firstRegistration = await request(app.getHttpServer())
      .post('/auth/register')
      .send({
        email: firstEmail,
        username: `e2e_${suffix}`,
        password: firstPassword,
        preferred_language: 'ru',
        country_code: 'RU',
      })
      .expect(201);

    const secondRegistration = await request(app.getHttpServer())
      .post('/auth/register')
      .send({
        email: secondEmail,
        username: `peer_${suffix}`,
        password: firstPassword,
        preferred_language: 'ru',
        country_code: 'RU',
      })
      .expect(201);

    accessToken = firstRegistration.body.accessToken;
    secondAccessToken = secondRegistration.body.accessToken;
    userId = firstRegistration.body.user.id;
    secondUserId = secondRegistration.body.user.id;

    const chat = await request(app.getHttpServer())
      .post(`/chats/private/${secondUserId}`)
      .set('Authorization', `Bearer ${accessToken}`)
      .expect(201);
    chatId = chat.body.id;
  });

  afterAll(async () => {
    await app?.close();
  });

  it('rejects requests to protected endpoints without a token', async () => {
    await request(app.getHttpServer()).get('/chats').expect(401);
    await request(app.getHttpServer()).get('/users/me').expect(401);
  });

  it('registers and logs in a user, then returns only public profile fields', async () => {
    const login = await request(app.getHttpServer())
      .post('/auth/login')
      .send({ email: firstEmail, password: firstPassword })
      .expect(201);

    expect(login.body.accessToken).toEqual(expect.any(String));
    expect(login.body.refreshToken).toEqual(expect.any(String));

    const profile = await request(app.getHttpServer())
      .get('/users/me')
      .set('Authorization', `Bearer ${login.body.accessToken}`)
      .expect(200);

    expect(profile.body).toMatchObject({ id: userId, language: 'ru', country: 'RU' });
    expect(profile.body).not.toHaveProperty('password');
    expect(profile.body).not.toHaveProperty('refreshToken');
  });

  it('creates a private chat and persists messages across HTTP requests', async () => {
    const members = await request(app.getHttpServer())
      .get(`/chats/${chatId}/members`)
      .set('Authorization', `Bearer ${accessToken}`)
      .expect(200);

    expect(members.body.map((member: { userId: number }) => member.userId)).toEqual(
      expect.arrayContaining([userId, secondUserId]),
    );

    const content = `E2E message ${randomUUID()}`;
    const sent = await request(app.getHttpServer())
      .post(`/messages/chat/${chatId}`)
      .set('Authorization', `Bearer ${accessToken}`)
      .send({ content, sourceLang: 'ru', targetLang: 'ru' })
      .expect(201);

    expect(sent.body).toMatchObject({ content, userId, chatId });

    const history = await request(app.getHttpServer())
      .get(`/messages/chat/${chatId}`)
      .set('Authorization', `Bearer ${secondAccessToken}`)
      .expect(200);

    expect(history.body).toEqual(expect.arrayContaining([
      expect.objectContaining({ id: sent.body.id, content, userId, chatId }),
    ]));
  });

  it('rejects invalid registration data and duplicate email addresses', async () => {
    await request(app.getHttpServer())
      .post('/auth/register')
      .send({ email: 'not-an-email', username: 'x', password: '123' })
      .expect(400);

    await request(app.getHttpServer())
      .post('/auth/register')
      .send({
        email: firstEmail,
        username: `other_${randomUUID().slice(0, 8)}`,
        password: firstPassword,
      })
      .expect(409);
  });

  it('sends translate and assist requests through Backend to the AI mock service', async () => {
    const translation = await request(app.getHttpServer())
      .post('/messages/translate')
      .set('Authorization', `Bearer ${accessToken}`)
      .send({ text: 'залить фундамент', source_lang: 'ru', target_lang: 'en' })
      .expect(201);

    expect(translation.body).toMatchObject({
      originalText: 'залить фундамент',
      translatedText: '[mock ru->en] залить фундамент',
      sourceLang: 'ru',
      targetLang: 'en',
      status: 'completed',
      mock: true,
    });

    const assist = await request(app.getHttpServer())
      .post('/messages/assist')
      .set('Authorization', `Bearer ${accessToken}`)
      .send({ text: 'Передайте отчет до пятницы', action: 'formal' })
      .expect(201);

    expect(assist.body).toMatchObject({
      originalText: 'Передайте отчет до пятницы',
      resultText: '[formal] Передайте отчет до пятницы',
      action: 'formal',
      status: 'completed',
      mock: true,
    });
  });

  it('does not expose a private chat to a user who is not a member', async () => {
    const outsider = await request(app.getHttpServer())
      .post('/auth/register')
      .send({
        email: `outsider-${randomUUID()}@example.test`,
        username: `out_${randomUUID().slice(0, 8)}`,
        password: firstPassword,
        preferred_language: 'ru',
      })
      .expect(201);

    await request(app.getHttpServer())
      .get(`/chats/${chatId}`)
      .set('Authorization', `Bearer ${outsider.body.accessToken}`)
      .expect(404);
  });
});
