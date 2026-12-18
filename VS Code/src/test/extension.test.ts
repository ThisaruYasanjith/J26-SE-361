import * as assert from 'assert';
import * as vscode from 'vscode';
import { JavaMethodUtils } from '../behavioural/javaMethodUtils';

suite('Extension Test Suite', () => {
	vscode.window.showInformationMessage('Start all tests.');

	test('stripJavaComments removes leading, inline, trailing, and block comments while keeping string literals', () => {
		const input = `// Record 216
public void persistProduct(Product product, Long productId, java.nio.file.Path path, java.nio.file.Path backupPath, String message, double amount, int quantity, boolean enabled) throws java.io.IOException {
    // inline comment
    productRepository.update(product); // trailing comment
    String url = "https://example.com /* not a comment */";
    /* multi-line
       block comment */
    product.setActive(enabled);
    productCatalogClient.sendConfirmation(product);
}`;

		const cleaned = JavaMethodUtils.stripJavaComments(input);

		assert.strictEqual(cleaned.startsWith('public void persistProduct('), true);
		assert.strictEqual(cleaned.includes('Record 216'), false);
		assert.strictEqual(cleaned.includes('inline comment'), false);
		assert.strictEqual(cleaned.includes('trailing comment'), false);
		assert.strictEqual(cleaned.includes('block comment'), false);
		assert.strictEqual(cleaned.includes('https://example.com /* not a comment */'), true);
	});

	test('findAllMethods ignores leading comments and strips comments from extracted fullCode', () => {
		const docText = `public class ProductService {
    // Record 216
    public void persistProduct(Product product) throws java.io.IOException {
        // save record
        productRepository.update(product);
    }
}`;

		const methods = JavaMethodUtils.findAllMethods(docText);
		assert.strictEqual(methods.length, 1);
		assert.strictEqual(methods[0].name, 'persistProduct');
		assert.strictEqual(methods[0].fullCode.startsWith('public void persistProduct('), true);
		assert.strictEqual(methods[0].fullCode.includes('Record 216'), false);
		assert.strictEqual(methods[0].fullCode.includes('save record'), false);
	});
});
