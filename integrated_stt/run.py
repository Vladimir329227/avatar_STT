#!/usr/bin/env python3
"""
Простой скрипт для запуска интегрированного STT
"""

import sys
import os

def check_dependencies():
    """Проверяет наличие необходимых зависимостей"""
    try:
        import whisper
        import speech_recognition
        import numpy
        import scipy
        print("✅ Все зависимости установлены")
        return True
    except ImportError as e:
        print(f"❌ Отсутствует зависимость: {e}")
        print("Установите зависимости: pip install -r requirements.txt")
        return False

def main():
    """Главная функция"""
    print("🎤 Интегрированный STT с кастомным микрофоном")
    print("=" * 50)
    
    # Проверяем зависимости
    if not check_dependencies():
        sys.exit(1)
    
    # Импортируем и запускаем STT
    try:
        from integrated_stt import main as stt_main
        stt_main()
    except KeyboardInterrupt:
        print("\n👋 Программа завершена пользователем")
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        sys.exit(1)

if __name__ == "__main__":
    main()

