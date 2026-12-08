import { defineConfig } from 'vitepress'

export default defineConfig({
  base: '/voice-drop/',
  cleanUrls: true,
  appearance: 'dark',
  title: 'VoiceDrop',
  description:
    'A small desktop window that drops files into Telegram as voice notes, round video notes, or documents.',

  head: [
    ['link', { rel: 'icon', href: '/voice-drop/icon.svg', type: 'image/svg+xml' }],
    ['meta', { name: 'theme-color', content: '#0D0F12' }]
  ],

  themeConfig: {
    logo: '/icon.svg',
    siteTitle: 'VoiceDrop',

    search: {
      provider: 'local',
      options: {
        locales: {
          ru: {
            translations: {
              button: {
                buttonText: 'Поиск',
                buttonAriaLabel: 'Поиск'
              },
              modal: {
                displayDetails: 'Показать подробности',
                resetButtonTitle: 'Сбросить запрос',
                backButtonTitle: 'Закрыть поиск',
                noResultsText: 'Ничего не найдено по запросу',
                footer: {
                  selectText: 'выбрать',
                  selectKeyAriaLabel: 'выбрать',
                  navigateText: 'перейти',
                  navigateUpKeyAriaLabel: 'вверх',
                  navigateDownKeyAriaLabel: 'вниз',
                  closeText: 'закрыть',
                  closeKeyAriaLabel: 'закрыть'
                }
              }
            }
          }
        }
      }
    },

    socialLinks: [
      { icon: 'github', link: 'https://github.com/ooodnakov/voice-drop' }
    ]
  },

  locales: {
    root: {
      label: 'English',
      lang: 'en-US',
      themeConfig: {
        nav: [
          {
            text: 'Guide',
            link: '/guide/install',
            activeMatch: '^/guide/(install|usage)'
          },
          {
            text: 'API Keys',
            link: '/guide/api-keys',
            activeMatch: '^/guide/api-keys'
          },
          {
            text: 'CLI & Internals',
            link: '/guide/architecture',
            activeMatch: '^/guide/(portable|architecture|building)'
          },
          {
            text: 'Download',
            link: 'https://github.com/ooodnakov/voice-drop/releases/latest'
          }
        ],
        sidebar: [
          {
            text: 'Getting Started',
            items: [
              { text: 'Install & Requirements', link: '/guide/install' },
              { text: 'Getting API Keys', link: '/guide/api-keys' },
              { text: 'First Run & Usage', link: '/guide/usage' }
            ]
          },
          {
            text: 'Reference',
            items: [
              { text: 'Portable Layout & Data', link: '/guide/portable' },
              { text: 'Architecture & CLI', link: '/guide/architecture' },
              { text: 'Building & Releases', link: '/guide/building' }
            ]
          }
        ]
      }
    },

    ru: {
      label: 'Русский',
      lang: 'ru-RU',
      link: '/ru/',
      title: 'VoiceDrop',
      description:
        'Компактное окно для отправки файлов в Telegram голосовыми сообщениями, кружочками или документами.',
      themeConfig: {
        nav: [
          {
            text: 'Гайд',
            link: '/ru/guide/install',
            activeMatch: '^/ru/guide/(install|usage)'
          },
          {
            text: 'API-ключи',
            link: '/ru/guide/api-keys',
            activeMatch: '^/ru/guide/api-keys'
          },
          {
            text: 'CLI и устройство',
            link: '/ru/guide/architecture',
            activeMatch: '^/ru/guide/(portable|architecture|building)'
          },
          {
            text: 'Скачать',
            link: 'https://github.com/ooodnakov/voice-drop/releases/latest'
          }
        ],
        sidebar: [
          {
            text: 'Начало работы',
            items: [
              { text: 'Установка и требования', link: '/ru/guide/install' },
              { text: 'Получение API-ключей', link: '/ru/guide/api-keys' },
              { text: 'Первый запуск и использование', link: '/ru/guide/usage' }
            ]
          },
          {
            text: 'Справочник',
            items: [
              { text: 'Portable-раскладка', link: '/ru/guide/portable' },
              { text: 'Устройство и CLI', link: '/ru/guide/architecture' },
              { text: 'Сборка и релизы', link: '/ru/guide/building' }
            ]
          }
        ],
        docFooter: {
          prev: 'Предыдущая страница',
          next: 'Следующая страница'
        },
        outline: {
          label: 'На этой странице'
        },
        returnToTopLabel: 'Наверх',
        sidebarMenuLabel: 'Меню',
        darkModeSwitchLabel: 'Оформление',
        lightModeSwitchTitle: 'Переключить на светлую тему',
        darkModeSwitchTitle: 'Переключить на тёмную тему',
        langMenuLabel: 'Язык'
      }
    }
  }
})
