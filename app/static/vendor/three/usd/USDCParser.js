import {
	Group
} from '../three.module.js';

class USDCParser {

	parse( buffer ) {

		// Local adaptation: r180 has no USDC implementation.
		throw new Error('此 USD 使用二进制 USDC，请先导出为 GLB 或 USDA');

	}

}

export { USDCParser };
