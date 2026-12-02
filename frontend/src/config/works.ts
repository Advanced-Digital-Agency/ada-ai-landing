/**
 * Концепт-сайты студии. Собираются в статику и живут на этом же домене
 * как самостоятельные страницы: /works/<slug>.
 * Исходники — отдельные репозитории организации Advanced-Digital-Agency,
 * список и сборка — scripts/works.json и scripts/build-works.mjs.
 */
export type Work = {
  slug: string;
  name: string;
  /** Что за проект и в каком формате */
  discipline: string;
  summary: string;
  href: string;
  cover: string;
  coverAlt: string;
};

export const works: Work[] = [
  {
    slug: "conterra",
    name: "CONTERRA",
    discipline: "Инженерно-строительная компания · корпоративный сайт",
    summary:
      "Пять страниц с собственной дизайн-системой: направления с интерактивным переключателем, концептуальные кейсы с фильтром, схема этапов и форма обращения.",
    href: "/works/conterra",
    cover: "/works-covers/conterra.jpg",
    coverAlt: "Первый экран корпоративного сайта CONTERRA со светлой архитектурной фотографией",
  },
  {
    slug: "nordline",
    name: "URAL STEEL",
    discipline: "Промышленная B2B-компания · одностраничный сайт",
    summary:
      "Лендинг поставщика оборудования: четыре направления, каталог с фильтрами и карточками товаров, инженерный подход, отрасли и форма подбора.",
    href: "/works/nordline",
    cover: "/works-covers/nordline.jpg",
    coverAlt: "Первый экран концепт-сайта URAL STEEL с промышленным цехом",
  },
  {
    slug: "aureon",
    name: "AUREON",
    discipline: "Архитектурное бюро · многостраничный сайт",
    summary:
      "Сайт бюро на английском: каталог из шести объектов, страницы проектов, раздел о студии и форма запроса с бюджетом и типом проекта.",
    href: "/works/aureon",
    cover: "/works-covers/aureon.jpg",
    coverAlt: "Первый экран концепт-сайта AUREON с домом среди сосен",
  },
  {
    slug: "olea",
    name: "OLEA",
    discipline: "Ресторан средиземноморской кухни · одностраничный сайт",
    summary:
      "Тёплая редакционная витрина ресторана: сезонное меню с переключателем форматов, история шефа, галерея зала и форма брони с проверкой полей.",
    href: "/works/olea",
    cover: "/works-covers/olea.jpg",
    coverAlt: "Зал ресторана OLEA с терракотовыми стенами, оливковыми банкетками и свечами",
  },
  {
    slug: "snabprom",
    name: "СНАБПРОМ",
    discipline: "Поставки промышленного оборудования · корпоративный лендинг",
    summary:
      "Лендинг поставщика оборудования из Китая: шесть направлений, услуги полного цикла, этапы работы, условия EXW/CIF/DDP и форма запроса с валидацией.",
    href: "/works/snabprom",
    cover: "/works-covers/snabprom.jpg",
    coverAlt: "Первый экран лендинга СНАБПРОМ с промышленным оборудованием",
  },
  {
    slug: "book-cafe",
    name: "BOOK CAFE",
    discipline: "Кофейня в Моршанске · лендинг с меню",
    summary:
      "Витрина кофейни с отдельной страницей меню: галерея зала, хиты, график работы, контакты и категории меню с ценами.",
    href: "/works/book-cafe",
    cover: "/works-covers/book-cafe.jpg",
    coverAlt: "Зал кофейни Book Cafe с книжными полками и бирюзовым светом",
  },
];
