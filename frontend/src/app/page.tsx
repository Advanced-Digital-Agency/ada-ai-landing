import type { Metadata } from "next";
import { Hero } from "@/components/home/Hero";
import { Advantages } from "@/components/home/Advantages";
import { ServicesShowcase } from "@/components/sections/ServicesShowcase";
import { WorksSection } from "@/components/home/WorksSection";
import { ProcessSection } from "@/components/home/ProcessSection";
import { PricingPreview } from "@/components/home/PricingPreview";
import { MaintenanceSection } from "@/components/home/MaintenanceSection";
import { CtaBlock } from "@/components/home/CtaBlock";
import { JsonLd } from "@/components/ui/JsonLd";
import { buildMetadata, jsonLdOrganization } from "@/lib/seo";

export const metadata: Metadata = buildMetadata({
  title: "Разработка сайтов, веб-приложений и поддержка | ADA",
  description:
    "Сайты, веб-приложения и техподдержка под ключ. Фиксируем цену и срок до старта, передаём код и остаёмся на поддержке. Разработка от 7 000 ₽, обслуживание от 1 490 ₽/мес.",
  path: "/",
  keywords: [
    "разработка сайтов",
    "разработка программного обеспечения",
    "обслуживание сайтов",
    "администрирование серверов",
    "обслуживание PostgreSQL",
    "техническая поддержка",
  ],
});

export default function HomePage() {
  return (
    <>
      <JsonLd data={jsonLdOrganization} id="home-jsonld" />
      <Hero />
      <Advantages />
      <ServicesShowcase />
      <WorksSection />
      <ProcessSection />
      <PricingPreview />
      <MaintenanceSection />
      <CtaBlock />
    </>
  );
}
