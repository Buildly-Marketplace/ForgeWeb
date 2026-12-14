#!/usr/bin/env python3
"""
Devotion.Fit Migration Script
Imports Devotion.Fit content into ForgeWeb database and generates the homepage
"""

import os
import sys
import json
import shutil
from datetime import datetime

# Add admin directory to path
script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, script_dir)

from database import ForgeWebDB

def migrate_devotion_fit():
    """Migrate Devotion.Fit site to ForgeWeb"""
    
    print("🏋️ Devotion.Fit Migration to ForgeWeb")
    print("=" * 50)
    
    # Initialize database
    db = ForgeWebDB()
    
    # 1. Set site configuration
    print("\n📝 Setting site configuration...")
    
    site_config = {
        "name": "Devotion.Fit",
        "url": "https://devotion.fit",
        "description": "Personal Training & Fitness Coaching by Eileen. Transform your body and mind with personalized online and in-person training sessions.",
        "author": "Eileen",
        "language": "en",
        "languages": ["en", "es"]
    }
    
    db.set_site_config('site', site_config)
    db.set_site_config('site_name', 'Devotion.Fit')
    db.set_site_config('site_description', site_config['description'])
    print("  ✓ Site configuration saved")
    
    # 2. Set branding
    print("\n🎨 Setting branding configuration...")
    
    branding_config = {
        "primaryColor": "#10b981",
        "secondaryColor": "#059669",
        "accentColor": "#34d399",
        "darkColor": "#0a0a0a",
        "lightColor": "#ecfdf5",
        "font": "Poppins",
        "logoPath": "assets/images/eileen-logo-badge.webp",
        "faviconPath": "assets/images/favicon.png"
    }
    
    db.set_site_config('branding', branding_config)
    print("  ✓ Branding configuration saved")
    
    # 3. Set design system
    print("\n🎯 Setting design system...")
    
    db.set_design_config(
        system_name='tailwind',
        cdn_urls=['https://cdn.tailwindcss.com'],
        body_classes='bg-dark-900 text-white font-sans antialiased',
        custom_css='''
        /* Devotion.Fit Custom Styles */
        ::-webkit-scrollbar { width: 6px; }
        ::-webkit-scrollbar-track { background: #0a0a0a; }
        ::-webkit-scrollbar-thumb { background: #10b981; border-radius: 3px; }
        
        .glass {
          background: rgba(10, 10, 10, 0.8);
          backdrop-filter: blur(12px);
        }
        
        .gradient-text {
          background: linear-gradient(135deg, #10b981 0%, #34d399 50%, #6ee7b7 100%);
          -webkit-background-clip: text;
          -webkit-text-fill-color: transparent;
          background-clip: text;
        }
        
        .hero-overlay {
          background: linear-gradient(180deg, rgba(0,0,0,0.3) 0%, rgba(0,0,0,0.7) 50%, rgba(10,10,10,1) 100%);
        }
        
        .pulse-glow {
          animation: pulse-glow 2s infinite;
        }
        
        @keyframes pulse-glow {
          0%, 100% { box-shadow: 0 0 20px rgba(16, 185, 129, 0.4); }
          50% { box-shadow: 0 0 40px rgba(16, 185, 129, 0.7); }
        }
        '''
    )
    print("  ✓ Design system saved")
    
    # 4. Add navigation items
    print("\n🧭 Adding navigation items...")
    
    nav_items = [
        {"title": "Services", "url": "#services", "title_es": "Servicios", "position": 1},
        {"title": "About", "url": "#about", "title_es": "Sobre Mí", "position": 2},
        {"title": "Pricing", "url": "#pricing", "title_es": "Precios", "position": 3},
        {"title": "Contact", "url": "#contact", "title_es": "Contacto", "position": 4},
    ]
    
    for item in nav_items:
        db.add_navigation_item(
            title=item['title'],
            url=item['url'],
            position=item['position'],
            is_active=True
        )
        print(f"  ✓ Added navigation: {item['title']}")
    
    # 5. Add homepage to pages table
    print("\n📄 Adding pages...")
    
    db.add_page(
        title="Home",
        slug="index",
        file_path="index.html",
        template="devotion-base",
        status="published"
    )
    print("  ✓ Added homepage")
    
    # 6. Set social media accounts
    print("\n📱 Setting social media accounts...")
    
    social_config = {
        "instagram": {
            "handle": "@devotion.fit",
            "url": "https://instagram.com/devotion.fit",
            "enabled": True
        },
        "facebook": {
            "url": "https://facebook.com/devotion.fit",
            "enabled": True
        },
        "youtube": {
            "url": "https://youtube.com/@devotion.fit",
            "enabled": True
        },
        "tiktok": {
            "handle": "@devotion.fit",
            "url": "https://tiktok.com/@devotion.fit",
            "enabled": True
        },
        "whatsapp": {
            "url": "https://wa.me/1234567890",
            "enabled": True
        },
        "email": "eileen@devotion.fit"
    }
    
    db.set_site_config('social', social_config)
    print("  ✓ Social media accounts saved")
    
    # 7. Save content sections for easy editing
    print("\n📦 Saving editable content sections...")
    
    content_sections = {
        "hero": {
            "tagline_en": "🏋️ Personal Training & Fitness Coaching",
            "tagline_es": "🏋️ Entrenamiento Personal & Coaching Fitness",
            "headline_en": "Transform Your Body & Mind",
            "headline_es": "Transforma Tu Cuerpo y Mente",
            "description_en": "Personalized fitness programs designed for your goals. Train online from anywhere or join me for in-person sessions. Your journey to a healthier you starts here.",
            "description_es": "Programas de fitness personalizados diseñados para tus metas. Entrena en línea desde cualquier lugar o únete a mis sesiones presenciales. Tu camino hacia una vida más saludable comienza aquí.",
            "cta_primary_en": "Start Your Journey",
            "cta_primary_es": "Comienza Tu Viaje",
            "cta_secondary_en": "View Programs",
            "cta_secondary_es": "Ver Programas",
            "background_image": "assets/images/blue.jpeg"
        },
        "stats": {
            "clients": "500+",
            "clients_label_en": "Clients Transformed",
            "clients_label_es": "Clientes Transformados",
            "experience": "10+",
            "experience_label_en": "Years Experience",
            "experience_label_es": "Años de Experiencia",
            "support": "24/7",
            "support_label_en": "Online Support",
            "support_label_es": "Soporte en Línea"
        },
        "about": {
            "name": "Eileen",
            "title_en": "Meet Your Trainer",
            "title_es": "Conoce a Tu Entrenadora",
            "bio_en": "I'm a certified personal trainer and nutrition coach dedicated to helping you achieve your fitness goals. With over 10 years of experience, I've helped hundreds of clients transform their bodies and lives.",
            "bio_es": "Soy entrenadora personal certificada y coach nutricional dedicada a ayudarte a alcanzar tus metas de fitness. Con más de 10 años de experiencia, he ayudado a cientos de clientes a transformar sus cuerpos y vidas.",
            "approach_en": "My approach combines science-based training methods with personalized attention. Whether you're looking to lose weight, build muscle, or improve your overall health, I'll create a custom program tailored to your unique needs.",
            "approach_es": "Mi enfoque combina métodos de entrenamiento basados en la ciencia con atención personalizada. Ya sea que busques perder peso, ganar músculo o mejorar tu salud en general, crearé un programa personalizado adaptado a tus necesidades únicas.",
            "certifications": ["NASM Certified", "ACE Certified", "Precision Nutrition"],
            "image": "assets/images/devotion.fit.png"
        },
        "pricing": [
            {
                "name_en": "Online Basic",
                "name_es": "Online Básico",
                "description_en": "Perfect for self-motivated individuals",
                "description_es": "Perfecto para personas automotivadas",
                "price": 49,
                "currency": "$",
                "period_en": "/month",
                "period_es": "/mes",
                "features_en": ["Custom Workout Plan", "Monthly Check-ins", "Email Support"],
                "features_es": ["Plan de Ejercicio Personalizado", "Revisiones Mensuales", "Soporte por Email"],
                "popular": False
            },
            {
                "name_en": "Online Premium",
                "name_es": "Online Premium",
                "description_en": "Complete online coaching experience",
                "description_es": "Experiencia completa de coaching",
                "price": 99,
                "currency": "$",
                "period_en": "/month",
                "period_es": "/mes",
                "features_en": ["Everything in Basic", "4 Live Video Sessions", "Nutrition Guidance", "WhatsApp Support"],
                "features_es": ["Todo lo del Básico", "4 Sesiones de Video", "Guía Nutricional", "Soporte por WhatsApp"],
                "popular": True
            },
            {
                "name_en": "In-Person",
                "name_es": "Presencial",
                "description_en": "Face-to-face personal training",
                "description_es": "Entrenamiento personal presencial",
                "price": 175,
                "currency": "$",
                "period_en": "/month",
                "period_es": "/mes",
                "features_en": ["8 In-Person Sessions", "Full Nutrition Plan", "Priority Scheduling", "24/7 Support"],
                "features_es": ["8 Sesiones Presenciales", "Plan Nutricional Completo", "Horarios Prioritarios", "Soporte 24/7"],
                "popular": False
            }
        ]
    }
    
    db.set_site_config('content_sections', content_sections)
    print("  ✓ Content sections saved")
    
    db.close()
    
    print("\n" + "=" * 50)
    print("✅ Migration complete!")
    print("\nNext steps:")
    print("  1. Restart ForgeWeb server")
    print("  2. Visit http://localhost:8000/admin/ to manage content")
    print("  3. Use the Branding page to update colors")
    print("  4. Use the Navigation page to update menu items")
    print("  5. Use the Page Editor to edit content")
    print("\n")

if __name__ == '__main__':
    migrate_devotion_fit()
