// Accept mono 16 kHz PCM16 on stdin. Never create audio or transcript files.
using System;
using System.IO;
using System.Text;
using System.Speech.AudioFormat;
using System.Speech.Recognition;

class Speech {
    static int Main() {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            using (var pcm = new MemoryStream())
            using (var recognizer = new SpeechRecognitionEngine()) {
                using (var input = Console.OpenStandardInput()) input.CopyTo(pcm);
                pcm.Position = 0;
                recognizer.LoadGrammar(new DictationGrammar());
                recognizer.SetInputToAudioStream(pcm, new SpeechAudioFormatInfo(
                    16000, AudioBitsPerSample.Sixteen, AudioChannel.Mono));
                using (var done = new System.Threading.ManualResetEvent(false)) {
                    Exception failure = null;
                    recognizer.SpeechRecognized += (sender, args) => Console.WriteLine(args.Result.Text);
                    recognizer.RecognizeCompleted += (sender, args) => {
                        failure = args.Error;
                        done.Set();
                    };
                    recognizer.RecognizeAsync(RecognizeMode.Multiple);
                    done.WaitOne();
                    if (failure != null) throw failure;
                }
                return 0;
            }
        } catch (Exception) {
            Console.Error.WriteLine("Windows dictation unavailable. Install a Windows speech language or choose another speech service.");
            return 1;
        }
    }
}
