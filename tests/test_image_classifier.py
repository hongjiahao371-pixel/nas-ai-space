from unittest import TestCase
from unittest.mock import patch
from app.services import rknn, intel_classifier


class ClassificationTests(TestCase):
    def test_family_evidence_does_not_claim_a_breed(self):
        item = dict(class_id=156,confidence=.37)
        probabilities = [0.] * 1001
        probabilities[151:154] = [.04, .5, .05]
        probabilities[269] = .38
        intel_classifier.add_group(item, probabilities)
        self.assertEqual(item['family_confidence'],.93)
        with patch.object(rknn, '_predict', return_value=item) as infer:
            self.assertEqual(rknn.quick_answer(b'x','图中是什么动物？'),'狗')
            self.assertEqual(rknn.quick_answer(b'x','这是什么品种的狗？'),'')
            self.assertEqual(rknn.quick_answer(b'x','图片中的狗和猫各有多少只？'),'')
            infer.assert_called_once()

    def test_uncertain_category_requires_two_views(self):
        a = dict(class_id=286, confidence=.72)
        b = dict(class_id=282, confidence=.81)
        dog = dict(class_id=156, confidence=.94)
        with patch.object(rknn, '_predict', side_effect=[a, b, a, dog, a, None]) as infer:
            for expected in ('猫','',''):
                self.assertEqual(rknn.quick_answer(b'pic','照片里的动物是什么？'),expected)
            self.assertTrue(infer.call_args.kwargs['center'])

    def test_two_views_must_be_identical_at_medium_confidence(self):
        a = dict(class_id=155, confidence=.66, family_confidence=.81)
        b = dict(class_id=155, confidence=.56, family_confidence=.75)
        with patch.object(rknn, "_predict", side_effect=[a, b, a, dict(b,class_id=156)]):
            self.assertEqual(rknn.quick_answer(b"pic", "是什么动物？"), "狗")
            self.assertEqual(rknn.quick_answer(b"pic", "是什么动物？"), "")

    def test_no_low_confidence_reply_or_inconsistent_family(self):
        with patch.object(rknn,'_predict',return_value=dict(class_id=509,confidence=.99)):
            self.assertEqual(rknn.quick_answer(b'pic','图里是什么物体？'),'键盘')
            self.assertEqual(rknn.quick_answer(b'pic','图里是什么动物？'),'')
        with patch.object(rknn,'_predict',return_value=dict(class_id=285,confidence=.12,family_confidence=.4)):
            self.assertEqual(rknn.quick_answer(b'pic','图中是什么动物？'),'')

    def test_invalid_hardware_response(self):
        with self.assertRaises(ValueError):
            intel_classifier.predict(b'x')
        with patch.object(intel_classifier,'available',return_value=True), patch.object(intel_classifier,'predict',
                return_value=dict(backend='openvino-gpu',class_id=156,confidence=.94,label='dog',inference_ms=0,
                                  family_confidence=float('nan'))):
            with self.assertRaises(ValueError):
                rknn._run(b'rgb')
