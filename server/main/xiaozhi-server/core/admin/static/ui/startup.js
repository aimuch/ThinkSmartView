"use strict";
const PAGES = { status: renderStatus, replay: renderReplay, how: renderHow, llm: renderLLM, calls: renderCallNames, grokbot: renderGrokBot, agents: renderAgents, devices: renderDeviceSettings, memory: renderMemory, cost: renderCost, asr: renderASR, tts: renderTTS, intent: renderIntent, commands: renderCommands, services: renderServices, kids: renderKids, album: renderAlbum, media: renderMedia, music: renderMedia, update: renderUpdate, backup: renderBackup };
applyUi();

route();
