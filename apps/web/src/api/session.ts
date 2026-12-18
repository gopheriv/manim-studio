import type { AccountStorage, BrowserSession } from '../types';
import { request } from './client';

export const sessionApi = {
  session: () => request<BrowserSession>('/api/session'),
  login: (username: string, password: string) => request<BrowserSession>('/api/session/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  }),
  logout: () => request<void>('/api/session/logout', { method: 'POST' }),
  /** Set a password from an operator's single-use invite or reset link, and sign in. */
  redeemLink: (token: string, password: string) => request<BrowserSession>('/api/session/redeem', {
    method: 'POST',
    body: JSON.stringify({ token, password }),
  }),
  signup: (username: string, password: string) => request<BrowserSession>('/api/session/signup', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  }),
  logoutEverywhere: () => request<void>('/api/session/logout-everywhere', { method: 'POST' }),
  changePassword: (currentPassword: string, newPassword: string) => request<void>('/api/account/password', {
    method: 'POST',
    body: JSON.stringify({ currentPassword, newPassword }),
  }),
  deleteAccount: (password: string, confirmUsername: string) => request<void>('/api/account/delete', {
    method: 'POST',
    body: JSON.stringify({ password, confirmUsername }),
  }),
  accountExportUrl: '/api/account/export',
  accountStorage: () => request<AccountStorage>('/api/account/storage'),
};
